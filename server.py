#!/usr/bin/env python3
"""TOXICODATA AI: protótipo de mapeamento bibliográfico e toxicológico.

Busca dados em APIs públicas e apresenta registros rastreáveis. Não fornece
conclusões clínicas nem substitui uma revisão sistemática.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import socket
import sqlite3
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST, PORT = "0.0.0.0", 8000
USER_AGENT = "TOXICODATA-AI/0.4 (local evidence-mapping prototype)"
MAX_RESULTS = 20
DB_PATH = Path(os.environ.get("TOXICODATA_DB", str(ROOT / "data" / "toxicodata.sqlite3")))

ORGANS = {
    "liver": {"label": "Sistema hepático / fígado", "terms": ["liver", "hepatic", "hepatotoxicity", "drug-induced liver injury", "DILI", "liver injury", "liver failure", "hepatitis"], "mesh": ["Liver Diseases"]},
    "kidney": {"label": "Sistema renal / rins", "terms": ["kidney", "renal", "nephrotoxicity", "acute kidney injury", "chronic kidney disease", "renal injury", "kidney failure"], "mesh": ["Kidney Diseases"]},
    "cardiovascular": {"label": "Sistema cardiovascular", "terms": ["cardiovascular", "heart", "cardiac", "cardiotoxicity", "QT prolongation", "arrhythmia", "myocardial injury", "heart failure"], "mesh": ["Cardiovascular Diseases", "Heart Diseases"]},
    "nervous": {"label": "Sistema nervoso central e periférico", "terms": ["nervous system", "neurotoxicity", "neurological", "neurotoxic", "neuropathy", "neurodegeneration", "encephalopathy"], "mesh": ["Nervous System Diseases"]},
    "respiratory": {"label": "Sistema respiratório", "terms": ["respiratory", "pulmonary toxicity", "lung injury", "pneumonitis", "pulmonary fibrosis", "respiratory failure"], "mesh": ["Respiratory Tract Diseases"]},
    "gastrointestinal": {"label": "Sistema gastrointestinal", "terms": ["gastrointestinal", "gastric", "stomach", "intestinal", "gastritis", "gastric ulcer", "peptic ulcer", "dyspepsia", "nausea", "vomiting", "gastrointestinal bleeding", "mucosal injury", "colitis"], "mesh": ["Gastrointestinal Diseases", "Stomach Diseases"]},
    "hematological": {"label": "Sistema hematológico", "terms": ["hematologic", "hematological", "hematotoxicity", "anemia", "agranulocytosis", "neutropenia", "thrombocytopenia", "myelotoxicity", "bone marrow suppression"], "mesh": ["Hematologic Diseases"]},
    "immune": {"label": "Sistema imunológico", "terms": ["immunotoxicity", "immune-mediated", "immunological", "hypersensitivity", "anaphylaxis", "autoimmune", "immune system"], "mesh": ["Immune System Diseases"]},
    "endocrine": {"label": "Sistema endócrino", "terms": ["endocrine", "endocrine toxicity", "hormonal", "hormone", "thyroid dysfunction", "adrenal", "metabolic disorder"], "mesh": ["Endocrine System Diseases"]},
    "reproductive": {"label": "Sistema reprodutor", "terms": ["reproductive toxicity", "reproductive", "gonadotoxicity", "fertility", "reproductive health", "embryotoxicity", "teratogenicity"], "mesh": ["Reproductive Health"]},
    "skin": {"label": "Sistema tegumentar / pele", "terms": ["skin", "cutaneous", "dermatologic", "dermatotoxicity", "rash", "dermatitis", "Stevens-Johnson syndrome", "toxic epidermal necrolysis"], "mesh": ["Skin Diseases"]},
    "musculoskeletal": {"label": "Sistema musculoesquelético", "terms": ["musculoskeletal", "myotoxicity", "muscle injury", "myopathy", "rhabdomyolysis", "bone toxicity", "osteotoxicity"], "mesh": ["Musculoskeletal Diseases"]},
    "general": {"label": "Toxicidade sistêmica / todos os sistemas", "terms": ["toxicity", "toxicology", "adverse effects", "drug safety", "adverse event", "side effect", "poisoning"], "mesh": ["Drug-Related Side Effects and Adverse Reactions"]},
}

RESOURCES = [
    {"name": "PubMed / NCBI E-utilities", "kind": "Bibliografia · consulta ativa", "active": True, "scope": "Busca de literatura biomédica e recuperação de metadados e resumos disponibilizados pelo PubMed.", "url": "https://pubmed.ncbi.nlm.nih.gov/", "limitation": "Não avalia automaticamente causalidade, qualidade metodológica ou elegibilidade para revisão sistemática."},
    {"name": "Europe PMC REST API", "kind": "Bibliografia · consulta ativa", "active": True, "scope": "Literatura de ciências da vida, metadados, resumos e registros relacionados; pode incluir preprints.", "url": "https://europepmc.org/RestfulWebService", "limitation": "Sobrepõe-se a outras bases; preprints não são equivalentes a estudos revisados por pares."},
    {"name": "Crossref REST API", "kind": "Metadados bibliográficos · consulta ativa", "active": True, "scope": "Metadados de publicações e DOI; descoberta bibliográfica complementar.", "url": "https://api.crossref.org/", "limitation": "Metadados são depositados por editoras e podem estar ausentes ou incompletos; não é uma base toxicológica."},
    {"name": "OpenAlex API", "kind": "Metadados bibliográficos · consulta ativa", "active": True, "scope": "Índice aberto de trabalhos acadêmicos, autores, instituições e conceitos.", "url": "https://docs.openalex.org/", "limitation": "Cobertura e metadados variam; resultados de busca precisam de triagem e validação no registro original."},
    {"name": "PubChem PUG REST", "kind": "Identidade química · consulta ativa", "active": True, "scope": "Resolução de nomes para CID, fórmula e InChIKey quando disponíveis.", "url": "https://pubchem.ncbi.nlm.nih.gov/docs/pug-rest-tutorial", "limitation": "Nomes podem ser ambíguos; confirmar identidade antes de combinar evidências."},
    {"name": "openFDA / FAERS", "kind": "Farmacovigilância · consulta ativa", "active": True, "scope": "Frequências agrupadas de termos de reação em notificações espontâneas dos EUA.", "url": "https://open.fda.gov/apis/drug/event/", "limitation": "Notificações não estabelecem causalidade nem incidência; sujeitos a subnotificação, duplicatas e confundimento."},
    {"name": "PubMed Central (PMC)", "kind": "Texto completo · acesso conforme licença", "active": False, "scope": "Artigos em texto completo de acesso aberto ou disponíveis sob condições específicas.", "url": "https://www.ncbi.nlm.nih.gov/pmc/", "limitation": "Este MVP não baixa nem analisa texto integral; disponibilidade e licença variam por artigo."},
    {"name": "LiverTox", "kind": "Base toxicológica · consulta manual", "active": False, "scope": "Informações clínicas e bibliográficas sobre lesão hepática induzida por medicamentos.", "url": "https://www.ncbi.nlm.nih.gov/books/NBK547852/", "limitation": "Este MVP não consulta automaticamente seus capítulos; conteúdo é específico para fígado."},
    {"name": "FDA DILIrank 2.0 / DILIst", "kind": "Base toxicológica · consulta manual", "active": False, "scope": "Conjuntos de dados de classificação relacionados a lesão hepática por medicamentos.", "url": "https://www.fda.gov/science-research/liver-toxicity-knowledge-base-ltkb", "limitation": "Referências e classificações não são estimativas individuais nem previsões de toxicidade crônica."},
    {"name": "ToxCast / invitroDB", "kind": "Ensaios experimentais · consulta manual", "active": False, "scope": "Ensaios in vitro de atividade biológica para triagem de perigos e mecanismos potenciais.", "url": "https://www.epa.gov/comptox-tools/exploring-toxcast-data", "limitation": "Atividade em ensaio não equivale automaticamente a dano clínico em órgão."},
    {"name": "Open TG-GATEs", "kind": "Dados experimentais · consulta manual", "active": False, "scope": "Dados toxicogenômicos, histopatológicos e bioquímicos experimentais.", "url": "https://dbarchive.biosciencedbc.jp/en/open-tggates/data-3.html", "limitation": "Cobertura de compostos, espécies e duração limitada; não representa anos de exposição humana."},
    {"name": "OPERA", "kind": "Modelos QSAR · consulta manual", "active": False, "scope": "Modelos abertos para estimativas de propriedades e endpoints selecionados.", "url": "https://ntp.niehs.nih.gov/whatwestudy/niceatm/comptox/ct-opera/opera", "limitation": "Endpoint, domínio de aplicabilidade e validação variam por modelo."},
    {"name": "ProTox 3.0", "kind": "Modelos preditivos · consulta manual", "active": False, "scope": "Plataforma de predição computacional de múltiplos endpoints toxicológicos.", "url": "https://tox.charite.de/protox3/", "limitation": "Predições não comprovam toxicidade clínica nem efeito crônico individual."},
    {"name": "OECD QSAR Toolbox", "kind": "Read-across / QSAR · consulta manual", "active": False, "scope": "Agrupamento de substâncias e apoio à avaliação de lacunas de dados toxicológicos.", "url": "https://www.oecd.org/en/data/tools/oecd-qsar-toolbox.html", "limitation": "Analogias e previsões exigem justificativa científica e revisão especializada."},
]

ALIASES = {
    "dipirona": ["dipyrone", "metamizole", "metamizole sodium", "novaminsulfone"],
    "metamizol": ["dipyrone", "metamizole", "metamizole sodium"],
    "metamizole": ["dipyrone", "metamizole sodium", "novaminsulfone"],
    "dipyrone": ["metamizole", "metamizole sodium", "novaminsulfone"],
    "paracetamol": ["acetaminophen"], "acetaminofeno": ["acetaminophen", "paracetamol"],
    "acetaminophen": ["paracetamol"], "ibuprofeno": ["ibuprofen"], "ibuprofen": ["ibuprofeno"],
    "aspirina": ["aspirin", "acetylsalicylic acid"], "acido acetilsalicilico": ["aspirin", "acetylsalicylic acid"],
    "aspirin": ["acetylsalicylic acid", "aspirina"], "naproxeno": ["naproxen"], "naproxen": ["naproxeno"],
}


def _http_json(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_text(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/xml,text/xml,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def _normalized(text: str) -> str:
    value = unicodedata.normalize("NFKD", str(text).casefold())
    return "".join(ch for ch in value if not unicodedata.combining(ch))


def _compound_names(compound: str) -> list[str]:
    original = compound.strip()
    return list(dict.fromkeys([original, *ALIASES.get(_normalized(original), [])]))


def _safe_term(term: str) -> str:
    return re.sub(r'["\[\]]', " ", term).strip()


def resolve_compound(compound: str) -> dict:
    url = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/" + urllib.parse.quote(compound, safe="") + "/cids/JSON"
    try:
        data = _http_json(url)
        cids = data.get("IdentifierList", {}).get("CID", [])[:5]
        if not cids:
            return {"status": "not_found", "query": compound, "candidates": []}
        props_url = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/" + ",".join(str(int(x)) for x in cids) + "/property/IUPACName,MolecularFormula,InChIKey/JSON"
        props = _http_json(props_url).get("PropertyTable", {}).get("Properties", [])
        candidates = [{"cid": p.get("CID"), "iupac_name": p.get("IUPACName"), "formula": p.get("MolecularFormula"), "inchikey": p.get("InChIKey"), "url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{p.get('CID')}"} for p in props]
        return {"status": "resolved" if len(candidates) == 1 else "ambiguous", "query": compound, "candidates": candidates}
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, urllib.error.HTTPError) as exc:
        return {"status": "unavailable", "query": compound, "message": str(exc), "candidates": []}


def _pubmed_terms(compound: str, organ: str) -> str:
    names = " OR ".join(f'"{_safe_term(n)}"[Title/Abstract]' for n in _compound_names(compound))
    selected = ORGANS.get(organ, ORGANS["general"])
    endpoints = [f'"{_safe_term(t)}"[Title/Abstract]' for t in selected["terms"]]
    endpoints += [f'"{_safe_term(t)}"[MeSH Terms]' for t in selected.get("mesh", [])]
    return f"(({names}) AND ({' OR '.join(endpoints)}))"


def _europe_query(compound: str, organ: str) -> str:
    names = " OR ".join(f'TITLE_ABS:"{_safe_term(n)}"' for n in _compound_names(compound))
    terms = " OR ".join(f'TITLE_ABS:"{_safe_term(t)}"' for t in ORGANS.get(organ, ORGANS["general"])["terms"])
    return f"({names}) AND ({terms})"


def _standard_article(**kwargs) -> dict:
    article = {"title": "Título não disponível", "authors": [], "year": "", "journal": "", "doi": "", "pmid": "", "pmcid": "", "abstract": "", "keywords": [], "mesh_terms": [], "document_type": "Não informado", "study_type": "Não informado", "organ": "Não informado", "dose": "Não informado", "exposure_duration": "Não informado", "mechanism": "Não informado", "biomarkers": "Não informado", "results": "Não informado", "limitations": "Não informado", "source": "", "sources": [], "url": ""}
    article.update(kwargs)
    return article


def search_pubmed(compound: str, organ: str, limit: int = MAX_RESULTS) -> dict:
    query = _pubmed_terms(compound, organ)
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    search_url = "https://pubmed.ncbi.nlm.nih.gov/?" + urllib.parse.urlencode({"term": query})
    try:
        params = urllib.parse.urlencode({"db": "pubmed", "term": query, "retmax": str(limit), "sort": "relevance", "retmode": "json"})
        result = _http_json(base + "esearch.fcgi?" + params).get("esearchresult", {})
        ids = result.get("idlist", [])
        if not ids:
            return {"query": query, "query_url": search_url, "search_names": _compound_names(compound), "count": int(result.get("count", "0")), "articles": [], "note": "Nenhum registro retornado; isso não demonstra ausência de evidência."}
        time.sleep(0.36)  # keep requests near NCBI's unauthenticated rate guidance
        fetch_url = base + "efetch.fcgi?" + urllib.parse.urlencode({"db": "pubmed", "id": ",".join(ids), "rettype": "abstract", "retmode": "xml"})
        root = ET.fromstring(_http_text(fetch_url))
        articles = []
        for item in root.findall(".//PubmedArticle"):
            med = item.find(".//MedlineCitation")
            pmid = (med.findtext(".//PMID") if med is not None else "") or ""
            title_node = item.find(".//ArticleTitle")
            title = "".join(title_node.itertext()).strip() if title_node is not None else "Título não disponível"
            abstract_parts = []
            for node in item.findall(".//Abstract/AbstractText"):
                label = node.attrib.get("Label")
                txt = "".join(node.itertext()).strip()
                if txt:
                    abstract_parts.append((f"{label}: " if label else "") + txt)
            journal = item.findtext(".//Journal/Title") or ""
            year = item.findtext(".//PubDate/Year") or item.findtext(".//DateCompleted/Year") or ""
            doi = ""
            for aid in item.findall(".//PubmedData/ArticleIdList/ArticleId"):
                if aid.attrib.get("IdType") == "doi":
                    doi = (aid.text or "").strip()
            pmcid = ""
            for aid in item.findall(".//PubmedData/ArticleIdList/ArticleId"):
                if aid.attrib.get("IdType") == "pmc":
                    pmcid = (aid.text or "").strip()
            mesh = ["".join(x.itertext()).strip() for x in item.findall(".//MeshHeading/DescriptorName")]
            pubtypes = ["".join(x.itertext()).strip() for x in item.findall(".//PublicationType")]
            authors = []
            for au in item.findall(".//AuthorList/Author")[:8]:
                name = " ".join(x for x in [au.findtext(".//ForeName"), au.findtext(".//LastName")] if x)
                if name: authors.append(name)
            articles.append(_standard_article(title=title, authors=authors, year=year, journal=journal, doi=doi, pmid=pmid, pmcid=pmcid, abstract="\n\n".join(abstract_parts), mesh_terms=mesh, document_type=", ".join(pubtypes) or "Não informado", source="PubMed", sources=["PubMed"], url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else search_url))
        return {"query": query, "query_url": search_url, "search_names": _compound_names(compound), "count": int(result.get("count", len(articles))), "articles": articles, "note": "Busca por composto + órgão/sistema. Registros recuperados não equivalem a estudos elegíveis."}
    except (urllib.error.URLError, TimeoutError, ValueError, ET.ParseError, KeyError, urllib.error.HTTPError) as exc:
        return {"query": query, "query_url": search_url, "search_names": _compound_names(compound), "count": 0, "articles": [], "error": str(exc), "note": "PubMed não pôde ser consultado nesta tentativa."}


def search_europe_pmc(compound: str, organ: str, limit: int = MAX_RESULTS) -> dict:
    query = _europe_query(compound, organ)
    api = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urllib.parse.urlencode({"query": query, "format": "json", "resultType": "core", "pageSize": str(limit), "sort": "RELEVANCE"})
    web = "https://europepmc.org/search?" + urllib.parse.urlencode({"query": query})
    try:
        data = _http_json(api)
        articles = []
        for x in data.get("resultList", {}).get("result", []):
            pmid, doi = x.get("pmid", ""), x.get("doi", "")
            ident = pmid or x.get("id", "")
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else (f"https://doi.org/{doi}" if doi else f"https://europepmc.org/article/{x.get('source','MED')}/{ident}")
            ji = x.get("journalInfo", {}) or {}
            journal = (ji.get("journal", {}) or {}).get("title", "")
            authors = [a.get("fullName", "") for a in (x.get("authorList", {}) or {}).get("author", [])[:8] if a.get("fullName")]
            article = _standard_article(title=x.get("title") or "Título não disponível", authors=authors, year=(x.get("firstPublicationDate", "") or "")[:4], journal=journal or x.get("journalTitle", ""), doi=doi, pmid=pmid, pmcid=x.get("pmcid", ""), abstract=x.get("abstractText", "") or "", document_type=x.get("pubType", "") or "Não informado", source="Europe PMC", sources=["Europe PMC"], url=url)
            articles.append(article)
        return {"query": query, "query_url": web, "count": int(data.get("hitCount", len(articles))), "articles": articles, "note": "Pode incluir registros sobrepostos e preprints; confira tipo e origem do documento."}
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, urllib.error.HTTPError) as exc:
        return {"query": query, "query_url": web, "count": 0, "articles": [], "error": str(exc), "note": "Europe PMC não pôde ser consultado nesta tentativa."}


def _generic_query(compound: str, organ: str) -> str:
    names = _compound_names(compound)
    terms = ORGANS.get(organ, ORGANS["general"])["terms"][:6]
    return " ".join([*names, *terms])


def search_crossref(compound: str, organ: str, limit: int = 12) -> dict:
    query = _generic_query(compound, organ)
    params = urllib.parse.urlencode({"query.bibliographic": query, "rows": str(limit), "select": "DOI,title,author,published-print,published-online,container-title,type,URL"})
    url = "https://api.crossref.org/works?" + params
    try:
        data = _http_json(url).get("message", {})
        articles = []
        for x in data.get("items", []):
            doi = x.get("DOI", "")
            dates = x.get("published-print", {}).get("date-parts") or x.get("published-online", {}).get("date-parts") or [[]]
            year = str(dates[0][0]) if dates and dates[0] else ""
            authors = [" ".join(y for y in [a.get("given"), a.get("family")] if y) for a in x.get("author", [])[:8]]
            title = (x.get("title") or ["Título não disponível"])[0]
            article = _standard_article(title=title, authors=authors, year=year, journal=(x.get("container-title") or [""])[0], doi=doi, document_type=x.get("type", "Não informado"), source="Crossref", sources=["Crossref"], url=x.get("URL") or (f"https://doi.org/{doi}" if doi else "https://search.crossref.org/"))
            articles.append(article)
        return {"query": query, "query_url": "https://search.crossref.org/?" + urllib.parse.urlencode({"q": query}), "count": int(data.get("total-results", len(articles))), "articles": articles, "note": "Crossref fornece metadados; relevância e cobertura dependem dos depósitos editoriais."}
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, urllib.error.HTTPError) as exc:
        return {"query": query, "query_url": "https://search.crossref.org/", "count": 0, "articles": [], "error": str(exc), "note": "Crossref não pôde ser consultado nesta tentativa."}


def _abstract_from_inverted(index: dict) -> str:
    if not isinstance(index, dict): return ""
    positions = []
    for word, offsets in index.items():
        for offset in offsets:
            if isinstance(offset, int): positions.append((offset, word))
    return " ".join(word for _, word in sorted(positions))


def search_openalex(compound: str, organ: str, limit: int = 12) -> dict:
    query = _generic_query(compound, organ)
    params = urllib.parse.urlencode({"search": query, "per-page": str(limit), "select": "id,doi,title,publication_year,type,authorships,primary_location,abstract_inverted_index,ids"})
    url = "https://api.openalex.org/works?" + params
    web = "https://openalex.org/works?" + urllib.parse.urlencode({"search": query})
    try:
        data = _http_json(url)
        articles = []
        for x in data.get("results", []):
            doi = (x.get("doi") or "").replace("https://doi.org/", "")
            ids = x.get("ids", {}) or {}
            pmid = (ids.get("pmid") or "").rsplit("/", 1)[-1]
            pmcid = (ids.get("pmcid") or "").rsplit("/", 1)[-1]
            authors = [((a.get("author") or {}).get("display_name", "")) for a in x.get("authorships", [])[:8]]
            loc = x.get("primary_location") or {}
            source = loc.get("source") or {}
            title = x.get("title") or "Título não disponível"
            articles.append(_standard_article(title=title, authors=[a for a in authors if a], year=str(x.get("publication_year") or ""), journal=source.get("display_name", ""), doi=doi, pmid=pmid, pmcid=pmcid, abstract=_abstract_from_inverted(x.get("abstract_inverted_index")), document_type=x.get("type", "Não informado"), source="OpenAlex", sources=["OpenAlex"], url=f"https://doi.org/{doi}" if doi else (x.get("id") or web)))
        count = (data.get("meta", {}) or {}).get("count", len(articles))
        return {"query": query, "query_url": web, "count": int(count), "articles": articles, "note": "OpenAlex é um índice acadêmico; seus resultados são pistas bibliográficas e exigem conferência."}
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, urllib.error.HTTPError) as exc:
        return {"query": query, "query_url": web, "count": 0, "articles": [], "error": str(exc), "note": "OpenAlex não pôde ser consultado nesta tentativa."}


def _fda_query(compound: str) -> str:
    names = _compound_names(compound)
    pieces = [re.sub(r"[^A-Za-z0-9 -]", "", n).strip().upper() for n in names if n.strip()]
    return "patient.drug.openfda.generic_name:(" + " OR ".join(f'"{x}"' for x in pieces) + ")"


def search_openfda(compound: str, limit: int = 10) -> dict:
    query = _fda_query(compound)
    url = "https://api.fda.gov/drug/event.json?" + urllib.parse.urlencode({"search": query, "count": "patient.reaction.reactionmeddrapt.exact", "limit": str(limit)})
    try:
        data = _http_json(url)
        reactions = [{"term": x.get("term", ""), "count": int(x.get("count", 0))} for x in data.get("results", [])]
        return {"query": query, "count": sum(x["count"] for x in reactions), "reactions": reactions, "available": True, "url": "https://open.fda.gov/apis/drug/event/", "note": "Frequências agregadas dos termos de reação nas notificações FAERS; não são incidência nem prova de causalidade."}
    except urllib.error.HTTPError as exc:
        return {"query": query, "count": 0, "reactions": [], "available": exc.code == 404, "url": "https://open.fda.gov/apis/drug/event/", "error": f"HTTP {exc.code}", "note": "A consulta openFDA não retornou grupos ou está indisponível; ausência de grupo não prova ausência de risco."}
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as exc:
        return {"query": query, "count": 0, "reactions": [], "available": False, "url": "https://open.fda.gov/apis/drug/event/", "error": str(exc), "note": "openFDA não pôde ser consultado nesta tentativa."}


def dedupe_articles(sources: list[dict]) -> list[dict]:
    unique, index = [], {}
    for result in sources:
        for raw in result.get("articles", []):
            article = dict(raw)
            doi = _normalized(article.get("doi", "")).replace("httpsdoiorg", "").strip()
            pmid = str(article.get("pmid", "")).strip()
            title = re.sub(r"[^a-z0-9]", "", _normalized(article.get("title", "")))
            key = ("pmid", pmid) if pmid else (("doi", doi) if doi else (("title", title) if title else None))
            if key is None:
                continue
            if key not in index:
                article["sources"] = list(dict.fromkeys(article.get("sources", [article.get("source", "")])) )
                index[key] = len(unique)
                unique.append(article)
            else:
                existing = unique[index[key]]
                existing["sources"] = list(dict.fromkeys(existing.get("sources", []) + article.get("sources", [article.get("source", "")])) )
                for field in ("doi", "pmid", "pmcid", "abstract", "journal", "year", "authors", "keywords", "mesh_terms"):
                    if not existing.get(field) and article.get(field):
                        existing[field] = article[field]
    return unique


def classify_study(article: dict) -> str:
    text = " ".join([article.get("document_type", ""), article.get("title", ""), article.get("abstract", "")]).lower()
    if any(x in text for x in ("systematic review", "meta-analysis", "meta analysis")): return "Revisão sistemática / meta-análise"
    if "review" in text: return "Revisão (tipo precisa de confirmação)"
    if any(x in text for x in ("case report", "case series")): return "Relato/série de casos"
    if any(x in text for x in ("randomized", "randomised", "clinical trial")): return "Ensaio clínico (triagem automática)"
    if any(x in text for x in ("in vitro", "cell line", "hepatocyte", "microsome")): return "In vitro (triagem automática)"
    if any(x in text for x in ("mouse", "mice", "rat", "rats", "animal model")): return "Estudo animal (triagem automática)"
    return "Não classificado automaticamente"


def _summary_sentence(article: dict, organ: str) -> str:
    abstract = re.sub(r"\s+", " ", article.get("abstract", "")).strip()
    if not abstract: return "Resumo não disponível; consultar o registro original."
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", abstract)
    terms = ORGANS.get(organ, ORGANS["general"])["terms"]
    scored = []
    for i, sentence in enumerate(sentences):
        s = sentence.strip(); low = s.casefold()
        score = sum(2 for t in terms if t.casefold() in low)
        score += sum(1 for t in ("adverse", "toxicity", "injury", "chronic", "long-term", "dose", "risk", "safety") if t in low)
        if len(s) >= 40: scored.append((score, -i, s))
    chosen = max(scored)[2] if scored else abstract[:420]
    return chosen[:420] + ("…" if len(chosen) > 420 else "")


def build_summary(results: list[dict], fda: dict, organ: str) -> dict:
    unique = dedupe_articles(results)
    highlights = [{"title": a["title"], "source": ", ".join(a.get("sources", [])), "excerpt": _summary_sentence(a, organ), "url": a.get("url", "")} for a in unique[:6]]
    per_source = [{"name": x.get("name", "Fonte"), "count": x.get("count", 0), "retrieved": len(x.get("articles", [])), "ok": not bool(x.get("error")), "error": x.get("error", "")} for x in results]
    abstracts = sum(bool(a.get("abstract")) for a in unique)
    text = (f"Busca exploratória para {ORGANS.get(organ, ORGANS['general'])['label'].lower()}: "
            + "; ".join(f"{x['name']}: {x['count']} resultado(s) informados pela fonte, {x['retrieved']} registro(s) exibidos" + (" (consulta indisponível)" if not x["ok"] else "") for x in per_source)
            + f". Foram recuperados {len(unique)} registros bibliográficos únicos nos itens exibidos após deduplicação por PMID, DOI ou título normalizado; {abstracts} contêm resumo. "
            + "As contagens de busca entre bases não são somáveis como artigos únicos; os resultados não foram triados como estudos elegíveis nem avaliados quanto a qualidade ou causalidade.")
    if fda.get("available"):
        text += " Dados FAERS/openFDA são notificações espontâneas e não estimam incidência nem comprovam causalidade."
    return {"text": text, "highlights": highlights, "unique_article_count": len(unique), "abstract_count": abstracts, "source_counts": per_source}


def run_mapping(compound: str, organ: str) -> dict:
    organ = organ if organ in ORGANS else "general"
    jobs = {
        "identity": lambda: resolve_compound(compound),
        "pubmed": lambda: search_pubmed(compound, organ),
        "europe_pmc": lambda: search_europe_pmc(compound, organ),
        "crossref": lambda: search_crossref(compound, organ),
        "openalex": lambda: search_openalex(compound, organ),
        "openfda": lambda: search_openfda(compound),
    }
    results = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(fn): key for key, fn in jobs.items()}
        for future in as_completed(futures):
            key = futures[future]
            try: results[key] = future.result()
            except Exception as exc: results[key] = {"count": 0, "articles": [], "error": str(exc), "note": "Fonte indisponível nesta consulta."}
    literature_keys = ["pubmed", "europe_pmc", "crossref", "openalex"]
    literature_results = [{"name": {"pubmed":"PubMed", "europe_pmc":"Europe PMC", "crossref":"Crossref", "openalex":"OpenAlex"}[k], **results[k]} for k in literature_keys]
    deduped = dedupe_articles(literature_results)
    for a in deduped: a["study_type"] = classify_study(a)
    payload = {
        "agent_name": "TOXICODATA AI – Agente Inteligente de Pesquisa em Toxicologia de Medicamentos",
        "compound": compound, "organ": organ, "organ_label": ORGANS[organ]["label"],
        "identity": results["identity"], "resources": RESOURCES,
        "literature_sources": literature_results, "articles": deduped,
        "openfda": results["openfda"],
        "summary": build_summary(literature_results, results["openfda"], organ),
        "audit": {"timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "compound_terms": _compound_names(compound), "organ_terms": ORGANS[organ]["terms"], "records_per_source": [{"source": x["name"], "query": x.get("query", ""), "query_url": x.get("query_url", ""), "reported_count": x.get("count", 0), "records_returned": len(x.get("articles", [])), "status": "unavailable" if x.get("error") else "queried"} for x in literature_results], "deduplication": "PMID, DOI e título normalizado; contagens por base mantidas separadas", "selection": "Sem triagem de texto completo ou critérios de inclusão/exclusão nesta versão."},
        "disclaimer": "Mapeamento exploratório. Não determina causalidade, segurança, dose, toxicidade crônica ou risco individual; resultados exigem revisão especializada.",
    }
    payload["library"] = save_mapping(payload)
    return payload


def _db_connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_database():
    with _db_connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS search_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp_utc TEXT NOT NULL,
            compound TEXT NOT NULL,
            organ TEXT NOT NULL,
            unique_records INTEGER NOT NULL DEFAULT 0,
            audit_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE TABLE IF NOT EXISTS articles (
            article_key TEXT PRIMARY KEY,
            doi TEXT, pmid TEXT, pmcid TEXT, title TEXT NOT NULL,
            year TEXT, journal TEXT, payload_json TEXT NOT NULL,
            first_seen_utc TEXT NOT NULL, last_seen_utc TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS article_sources (
            article_key TEXT NOT NULL REFERENCES articles(article_key) ON DELETE CASCADE,
            source TEXT NOT NULL,
            PRIMARY KEY(article_key, source)
        );
        CREATE TABLE IF NOT EXISTS run_articles (
            run_id INTEGER NOT NULL REFERENCES search_runs(id) ON DELETE CASCADE,
            article_key TEXT NOT NULL REFERENCES articles(article_key) ON DELETE CASCADE,
            PRIMARY KEY(run_id, article_key)
        );
        CREATE TABLE IF NOT EXISTS run_scope (
            run_id INTEGER NOT NULL REFERENCES search_runs(id) ON DELETE CASCADE,
            entity_type TEXT NOT NULL,
            entity_label TEXT NOT NULL,
            relation TEXT NOT NULL DEFAULT 'query_scope',
            PRIMARY KEY(run_id, entity_type, entity_label)
        );
        CREATE INDEX IF NOT EXISTS idx_articles_year ON articles(year);
        CREATE INDEX IF NOT EXISTS idx_runs_compound ON search_runs(compound);
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(search_runs)")}
        if "audit_json" not in columns:
            conn.execute("ALTER TABLE search_runs ADD COLUMN audit_json TEXT NOT NULL DEFAULT '{}'")


def _article_key(article: dict) -> str:
    doi = _normalized(article.get("doi", "")).replace("https://doi.org/", "").strip()
    pmid = str(article.get("pmid", "")).strip()
    pmcid = str(article.get("pmcid", "")).strip()
    if pmid: raw = "pmid:" + pmid
    elif doi: raw = "doi:" + doi
    elif pmcid: raw = "pmcid:" + pmcid
    else: raw = "title:" + re.sub(r"[^a-z0-9]", "", _normalized(article.get("title", "")))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def save_mapping(payload: dict) -> dict:
    """Persist retrieved bibliographic records and query scope locally, not scientific causal edges."""
    init_database()
    timestamp = payload.get("audit", {}).get("timestamp_utc") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    articles = payload.get("articles", [])
    with _db_connect() as conn:
        cursor = conn.execute("INSERT INTO search_runs(timestamp_utc,compound,organ,unique_records,audit_json) VALUES(?,?,?,?,?)",
                              (timestamp, payload.get("compound", ""), payload.get("organ", "general"), len(articles), json.dumps(payload.get("audit", {}), ensure_ascii=False)))
        run_id = cursor.lastrowid
        for entity_type, label in (("compound", payload.get("compound", "")), ("organ_scope", payload.get("organ_label", ""))):
            if label:
                conn.execute("INSERT OR IGNORE INTO run_scope(run_id,entity_type,entity_label,relation) VALUES(?,?,?,'query_scope')", (run_id, entity_type, label))
        for article in articles:
            key = _article_key(article)
            existing = conn.execute("SELECT payload_json FROM articles WHERE article_key=?", (key,)).fetchone()
            merged = json.loads(existing["payload_json"]) if existing else {}
            for field, value in article.items():
                if value and (not merged.get(field) or field in ("sources",)):
                    if field == "sources": merged[field] = list(dict.fromkeys(merged.get(field, []) + value))
                    else: merged[field] = value
            sources = list(dict.fromkeys(article.get("sources", []) or ([article.get("source")] if article.get("source") else [])))
            merged["sources"] = list(dict.fromkeys(merged.get("sources", []) + sources))
            conn.execute("""INSERT INTO articles(article_key,doi,pmid,pmcid,title,year,journal,payload_json,first_seen_utc,last_seen_utc)
                VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(article_key) DO UPDATE SET
                doi=COALESCE(NULLIF(excluded.doi,''),articles.doi), pmid=COALESCE(NULLIF(excluded.pmid,''),articles.pmid),
                pmcid=COALESCE(NULLIF(excluded.pmcid,''),articles.pmcid), title=CASE WHEN excluded.title!='Título não disponível' THEN excluded.title ELSE articles.title END,
                year=COALESCE(NULLIF(excluded.year,''),articles.year), journal=COALESCE(NULLIF(excluded.journal,''),articles.journal),
                payload_json=excluded.payload_json,last_seen_utc=excluded.last_seen_utc""",
                (key, article.get("doi", ""), article.get("pmid", ""), article.get("pmcid", ""), article.get("title", "Título não disponível"), article.get("year", ""), article.get("journal", ""), json.dumps(merged, ensure_ascii=False), timestamp, timestamp))
            for source in sources:
                conn.execute("INSERT OR IGNORE INTO article_sources(article_key,source) VALUES(?,?)", (key, source))
            conn.execute("INSERT OR IGNORE INTO run_articles(run_id,article_key) VALUES(?,?)", (run_id, key))
    return get_library_stats()


def get_library_stats() -> dict:
    init_database()
    with _db_connect() as conn:
        stats = conn.execute("SELECT (SELECT COUNT(*) FROM search_runs) searches,(SELECT COUNT(*) FROM articles) unique_articles,(SELECT COUNT(*) FROM article_sources) source_links,(SELECT COUNT(*) FROM run_scope) scope_links").fetchone()
        sources = conn.execute("SELECT source,COUNT(*) AS n FROM article_sources GROUP BY source ORDER BY n DESC,source").fetchall()
        years = conn.execute("SELECT year,COUNT(*) AS n FROM articles WHERE year GLOB '[0-9][0-9][0-9][0-9]' GROUP BY year ORDER BY year").fetchall()
    return {"searches": stats["searches"], "unique_articles": stats["unique_articles"], "source_links": stats["source_links"], "scope_links": stats["scope_links"], "sources": [{"name": r["source"], "count": r["n"]} for r in sources], "years": [{"year": r["year"], "count": r["n"]} for r in years], "storage": "local_sqlite", "ml_ready": False, "message": "Base local de registros bibliográficos e escopo de consultas; relações de escopo não são relações causais."}


def get_history(limit: int = 12) -> list[dict]:
    init_database()
    with _db_connect() as conn:
        rows = conn.execute("SELECT id,timestamp_utc,compound,organ,unique_records,audit_json FROM search_runs ORDER BY id DESC LIMIT ?", (max(1,min(int(limit),50)),)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["audit"] = json.loads(item.pop("audit_json") or "{}")
        result.append(item)
    return result


def export_library_csv() -> bytes:
    init_database()
    with _db_connect() as conn:
        rows = conn.execute("SELECT a.*,GROUP_CONCAT(s.source,'; ') AS sources FROM articles a LEFT JOIN article_sources s USING(article_key) GROUP BY a.article_key ORDER BY a.year DESC,a.title").fetchall()
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["title","authors","year","journal","doi","pmid","pmcid","sources","study_type","abstract","url"])
    for row in rows:
        data = json.loads(row["payload_json"])
        writer.writerow([row["title"], "; ".join(data.get("authors", [])), row["year"], row["journal"], row["doi"], row["pmid"], row["pmcid"], row["sources"] or "", data.get("study_type", ""), data.get("abstract", ""), data.get("url", "")])
    return ("\ufeff" + stream.getvalue()).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, content_type: str, extra_headers: dict | None = None):
        self.send_response(status); self.send_header("Content-Type", content_type); self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Cache-Control", "no-store")
        for name, value in (extra_headers or {}).items(): self.send_header(name, value)
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self._send(200, (ROOT / "static" / "index.html").read_bytes(), "text/html; charset=utf-8"); return
        if parsed.path == "/api/library/stats":
            self._send(200, json.dumps(get_library_stats(), ensure_ascii=False).encode(), "application/json; charset=utf-8"); return
        if parsed.path == "/api/history":
            self._send(200, json.dumps({"items": get_history()}, ensure_ascii=False).encode(), "application/json; charset=utf-8"); return
        if parsed.path == "/api/export.csv":
            self._send(200, export_library_csv(), "text/csv; charset=utf-8", {"Content-Disposition": 'attachment; filename="toxicodata-biblioteca.csv"'}); return
        if parsed.path == "/api/search":
            params = urllib.parse.parse_qs(parsed.query)
            compound = (params.get("compound", [""])[0] or "").strip()[:120]
            organ = params.get("organ", ["liver"])[0]
            if not compound:
                self._send(400, b'{"error":"Informe um medicamento ou composto."}', "application/json; charset=utf-8"); return
            try:
                payload = run_mapping(compound, organ)
                self._send(200, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            except Exception as exc:
                self._send(500, json.dumps({"error": str(exc)}, ensure_ascii=False).encode(), "application/json; charset=utf-8")
            return
        self._send(404, b"Not found", "text/plain; charset=utf-8")

    def log_message(self, fmt, *args): print("[%s] %s" % (self.log_date_time_string(), fmt % args))


def serve():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.0.2.1", 80))
        lan_ip = probe.getsockname()[0]
        probe.close()
    except OSError:
        lan_ip = "<IP-DO-COMPUTADOR>"
    print(f"TOXICODATA AI aberto neste computador: http://127.0.0.1:{PORT}")
    print(f"Acesso na mesma rede Wi-Fi: http://{lan_ip}:{PORT}")
    print("Acesso sem senha; use apenas em rede confiável e não exponha à internet. Ctrl+C para encerrar.")
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()


if __name__ == "__main__": serve()
