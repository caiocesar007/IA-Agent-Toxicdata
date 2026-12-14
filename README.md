# TOXICODATA AI — Agente Inteligente de Pesquisa em Toxicologia de Medicamentos

Protótipo local de mapeamento exploratório de literatura e registros públicos. Ajuda a identificar referências sobre um medicamento e um órgão/sistema, preservando a consulta usada, as fontes e os limites de cada resultado. Esta versão mantém um acervo bibliográfico local em SQLite para consolidar registros entre buscas, consultar histórico e exportar referências em CSV. Não é uma revisão sistemática concluída, ferramenta clínica ou modelo de previsão de toxicidade. O comportamento científico planejado está documentado em `AGENT_PROMPT.md`; **o servidor desta versão ainda não está conectado a um LLM**, então a síntese é descritiva e baseada em regras.

## Executar

Requisitos: Python 3.10+ e internet para consultar os serviços externos. Nenhuma biblioteca adicional é necessária.

```bash
python3 server.py
```

No Windows, use `py -3 server.py`. Abra `http://127.0.0.1:8000` no computador que executa o servidor. Mantenha a janela do terminal aberta e encerre com `Ctrl+C`.

### Acesso pelo celular na mesma rede

O servidor informa no terminal o endereço local do computador. Conecte celular e computador à mesma rede Wi-Fi e abra esse endereço no navegador do celular. Pode ser necessário permitir Python no firewall para a rede privada. Este protótipo não tem autenticação nem HTTPS: use apenas em rede confiável; não encaminhe a porta nem o exponha à internet.

## Funções implementadas

- Busca por composto/medicamento e um dos 12 sistemas: hepático, renal, cardiovascular, nervoso, respiratório, gastrointestinal, hematológico, imunológico, endócrino, reprodutor, tegumentar, musculoesquelético ou sistêmico.
- Expansão de sinônimos curados para alguns medicamentos comuns (por exemplo, dipirona/metamizol, paracetamol/acetaminofeno, ibuprofeno e aspirina). Não é tradutor geral nem substitui confirmação química.
- Busca ativa em **PubMed, Europe PMC, Crossref e OpenAlex**, além de resolução de nome no **PubChem** e consulta de frequências agrupadas no **openFDA/FAERS**.
- Identificação química apresenta candidatos do PubChem e mantém ambiguidade explícita; não escolhe um composto silenciosamente.
- Deduplicação dos registros exibidos por PMID, DOI ou título normalizado; a ficha consolidada conserva a lista de bases em que o registro apareceu.
- Exibição de títulos, autores disponíveis, ano, periódico, DOI/PMID/PMCID quando fornecidos, resumo quando disponível, tipo de documento e link.
- Painel de auditoria com consultas efetivamente enviadas, links, contagens comunicadas por cada API e número de itens devolvidos nesta página.
- Resumo descritivo, lista de destaques e gráficos exploratórios de itens por fonte, ano e classificação preliminar do tipo de documento, construídos somente com os registros recebidos.
- Estados de erro separados por fonte. As demais buscas podem continuar se uma API falhar.
- Biblioteca local SQLite: armazena pesquisas, estratégia/contagens de auditoria, referências deduplicadas, procedência por fonte e escopo da consulta; não grava relações causais ou conclusões toxicológicas.
- Histórico de pesquisas recentes com opção de repetir a consulta.
- Exportação CSV do acervo bibliográfico consolidado.
- Interface atualizada com fonte maior, cabeçalho roxo e navegação lateral com ícones para fontes integradas e modelos/bases catalogados.

## Fontes: consulta ativa versus catálogo

**Consultas ativas neste MVP:** PubMed, Europe PMC, Crossref, OpenAlex, PubChem e openFDA. Cada fonte retorna seu próprio estado e contagens; uma fonte indisponível não é apresentada como consultada com sucesso.

**Referências catalogadas, mas não consultadas automaticamente:** PubMed Central em texto completo, LiverTox, DILIrank/DILIst, ToxCast, Open TG-GATEs, OPERA, ProTox 3.0 e OECD QSAR Toolbox. As fichas do catálogo são links para exploração; sua presença não indica que dados daquele medicamento foram recuperados.

Scopus, Web of Science, VigiAccess e DrugBank não são integrados nesta versão. Acesso depende de licenças, credenciais ou mecanismos autorizados. O MVP não contorna paywalls nem recolhe texto integral protegido.

## Limites metodológicos importantes

- A busca atual é exploratória e combina termos do medicamento com termos de órgão/sistema. Não executa as três estratégias independentes (específica, ampliada e mecanística) em todas as bases, nem aplica filtros de período configuráveis.
- Contagens reportadas por diferentes bases podem sobrepor-se; contagem de hits e itens devolvidos não é o número de estudos elegíveis. Deduplicação é aproximada; títulos normalizados podem produzir falsos pareamentos.
- A classificação automática do tipo de estudo é apenas uma triagem heurística baseada em metadados e texto do título/resumo. Não deve ser tratada como classificação validada. Campos metodológicos não recuperados ficam como “Não informado”.
- A síntese não é escrita por LLM; seleciona trechos de resumos para leitura e resume contagens. Não extrai de modo validado dose, duração, mecanismos, biomarcadores, limitações ou conclusões dos autores.
- Os gráficos refletem registros devolvidos nesta página e metadados disponíveis, não toda a literatura indexada. Não há rede de coocorrência, matriz fármaco–órgão nem fluxograma PRISMA nesta versão.
- O histórico e o catálogo persistem apenas localmente no arquivo SQLite criado em `data/`; ainda não há login, sincronização entre dispositivos, busca incremental, exportação RIS/BibTeX/Excel/PDF ou mecanismo de backup automático. O CSV contém referências consolidadas.
- A biblioteca local é uma base de evidências bibliográficas em formação, não um grafo validado de conhecimento científico. O vínculo entre medicamento e órgão registra apenas o escopo selecionado na pesquisa. Não há treino nem inferência de Machine Learning; isso exigiria dados suficientes, rótulos confiáveis, validação externa e governança.
- As notificações do FAERS são relatos espontâneos e não estabelecem causalidade ou incidência; podem conter duplicatas, múltiplos medicamentos e subnotificação.
- Ausência de resultado nesta busca não é evidência de ausência de efeito. Resultados de estudos in vitro ou animais não devem ser extrapolados automaticamente para humanos.

## Segurança e uso responsável

Não use este protótipo para diagnóstico, decisão de tratamento, dose, interrupção de medicamento, avaliação individual de segurança ou liberação de laudo. Toda interpretação toxicológica requer conferência da fonte original e avaliação por profissionais/pesquisadores qualificados. Para revisão sistemática, são necessários protocolo, critérios explícitos, busca documentada em fontes apropriadas, triagem e avaliação metodológica; esta ferramenta não conclui essas etapas.

## Testes

```bash
python3 -m unittest discover -s tests -v
```

Os testes usam respostas simuladas localmente para verificar montagem de consultas, mapeamento de respostas, deduplicação e comportamento de falha; não comprovam disponibilidade atual das APIs externas.

## Arquivos

- `server.py`: servidor, conectores das APIs e armazenamento local SQLite.
- `static/index.html`: interface responsiva.
- `tests/test_server.py`: testes automatizados locais.
- `data/toxicodata.sqlite3`: criado automaticamente após a primeira pesquisa; contém o acervo persistente local. Faça backup desse arquivo se quiser preservar as buscas.
