# Nota Técnica de Mudança de Escopo e Refinamento Metodológico (Relatório FAPESC)

**Projeto:** Sistema de IA para Detecção e Foto-Identificação de Botos-pescadores (*Tursiops truncatus gephyreus*) — UDESC / Laboratório de Zoologia (Chamada FAPESC 35/2025)  
**Data de referência:** 2026-12-12  
**Documentos-fonte:** `revisao renovacao/adr-001-pivo-plataforma.md`, `reId-scripts/docs/plan/ESTADO-ATUAL.md`, `reId-scripts/docs/adr/005-protocolo-e-escopo-das-alegacoes.md` e `reId-scripts/results/INDEX.md`.

---

## 1. Nota de Mudança de Escopo — Etapa 1 (Plataforma Operacional: `catalogo-botos-app` → `DolphinID`)

### O que constava no plano original de renovação
A Etapa 1 do plano de renovação (set/2026 – jan/2027) previa o desenvolvimento e a implantação da plataforma web `catalogo-botos-app` (SGIACB), originalmente especificada com arquitetura distribuída em múltiplos serviços (Docker Compose, PostgreSQL 16 + pgvector, Redis + Celery, ONNX Runtime e frontend separado).

### Decisão arquitetural adotada (`ADR-001`)
Após avaliação de proporcionalidade para a realidade operacional do Laboratório de Zoologia (~2.000 fotografias no catálogo, 2 a 5 pesquisadores usuários, operação em workstation local sem equipe dedicada de infraestrutura), a implementação foi consolidada na aplicação **`DolphinID`** — monólito local de processo único (**FastAPI + SQLite + SPA web vanilla**, iniciado com um único comando `uv run python run.py`).

### Preservação integral dos requisitos funcionais
A simplificação restringiu-se exclusivamente à camada de infraestrutura, **preservando todos os requisitos funcionais e científicos previstos**:
- **Catálogo mutável em banco de dados** (`CatalogImage` / `CatalogCrop` em SQLite como fonte única de verdade, com reconstrução controlada do índice vetorial sob demanda);
- **Fluxo multi-crop sem auto-confirmação**, garantindo que toda entrada no catálogo passe por decisão explícita do biólogo curador;
- **Rastreabilidade e curadoria avançada:** `image_id` por hash SHA-256, extração de EXIF (data/GPS), agrupamento automático por encontro (`T-03`), parser de lado (`L/R`), telemetria de revisão (`rank_of_confirmed` e `review_duration_ms` para futura validação de esforço humano `T-23`), mapa local de avistamentos GPS (100% offline, preservando privacidade de fauna) e exportação CSV/HTML por recorte;
- **Arquitetura plugável de Re-ID e preparação *open-set*:** desacoplamento do extrator de embeddings (`v5` ou `MiewID-msv3` com guarda contra mistura de espaços vetoriais) e gancho configurável de rejeição (*"Sem correspondência confiável"*), permitindo incorporar sem reescrita as decisões experimentais finais (`T-13` e `T-15.2`).

**Conclusão operacional:** a entrega da Etapa 1 foi cumprida com menor custo de manutenção e maior autonomia para os biólogos do laboratório, eliminando dependências de servidores ou containers.

---

## 2. Nota de Refinamento Metodológico — Revisão das Métricas de Avaliação (`T-09` / `ADR-005`)

### Correção das métricas históricas
Relatórios anteriores do primeiro ciclo reportaram valores de **88,59% Top-1 / 86,98% mAP** sobre o catálogo (`1.385` imagens, `45` IDs) e **95,52% Top-1 / 95,07% mAP** sobre o subconjunto de 9 indivíduos de maior ocorrência (`692` imagens). Uma auditoria metodológica conduzida nesta etapa demonstrou que:
1. ambas as medições correspondiam a **auto-recuperação sobre o próprio conjunto de treino** (verificado arquivo a arquivo: `777/777` fotos do subconjunto de 9 indivíduos integravam o treino), infladas ainda pela presença de rajadas consecutivas de disparo contínuo;
2. portanto, esses números servem apenas como diagnóstico histórico de separabilidade no treino, **não** como estimativa de generalização em campo.

### Protocolo honesto implantado e evidência atual
Foi implantado um *harness* único de avaliação auditável (`reId-scripts/src/eval/harness.py`, `221` testes automatizados) com manifesto endereçado por conteúdo (`1.885` imagens únicas, `2.436` crops canônicos `crops-384`), partição estritamente disjunta por **encontro** (`encounter_id`, evitando vazamento de rajadas) e split temporal versionado (`temporal-v1`, hash `6a1aed066d437bf6`: **242 consultas de 2025 / 1.140 galeria ≤ 2024; 34 indivíduos consultados / 60 na galeria; 123 / 386 encontros; atribuição provisória `unique`; sem `min_samples` adicional na avaliação**).

Os principais achados retrospectivos sob esse protocolo foram:
- **Auditoria de exposição do modelo legado `v5` (`R-02` e `R-04` preliminar):** `205/242` consultas e `103/123` encontros do split temporal haviam integrado o conjunto do processo antigo de treino/seleção do `v5`. Separando os estratos, o `v5` atingiu `69,60%` mAP nas `205` consultas expostas, mas caiu para **`3,37%` mAP (`0,00%` Top-1)** nas `37` consultas não expostas (`20` encontros, `9` IDs).
- **Baseline fundacional externo `MiewID-msv3` (`T-10` e `T-11`):** no conjunto completo obteve `71,49%` Top-1 (`84,71%` Top-5 por identidade) e `40,08%` mAP; nas `37` consultas não expostas ao `v5`, alcançou **`26,78%` mAP (`45,95%` Top-1)** — superando o `v5` em **`+23,42 pp` de mAP** (IC95% clusterizado por encontro `[+0,1174, +0,3801]`). O ajuste local inicial (`T-11`) degradou o mAP em `-2,01 pp` sob os rótulos provisórios `v1`.
- **Baseline clássico sem *deep learning* (`T-08`):** `RootSIFT + LNBNN + RANSAC` obteve `4,15%` mAP (`12,81%` Top-1), confirmando que abordagens clássicas por pontos locais não são competitivas frente ao modelo fundacional neste acervo.
- **Reprodutibilidade e custo em GPU (`T-18.1`):** em execução reproduzida em `commit` limpo na `RTX 3060 Laptop GPU`, `v5` operou a `5,74 ms/crop` (`367 MB` VRAM) e `MiewID-msv3` a `27,04 ms/crop` (`1.393 MB` VRAM), comprovando viabilidade confortável na workstation local.
- **Diagnóstico de detecção em campo (`T-16.1`):** inventário por foto em `Embarque_01_03_26` (`746` fotos) registrou `395/746` fotos sem detecção em `conf >= 0,15` (`52,95%`); um pacote de revisão visual de 24 fotos pré-anotadas está pronto para quantificar o recall real com os biólogos (`H-05`).

### Próximos marcos dependentes de validação biológica e infraestrutura
1. **Revisão curatorial do catálogo (`H-01 r2`) e piloto de detecção (`H-05`):** com o retorno (mesmo parcial) dos biólogos, a pipeline já pré-construída e testada gerará o mapa `v2`, reavaliará as matrizes preservadas sem custo de GPU (`R-04` completa), fechará a avaliação *open-set* (`T-15.1`) e subsidiará a escolha oficial do modelo (`T-13`) e do limiar operacional (`T-15.2`).
2. **Etapa 2 (Vídeo e Drone):** condicionada à disponibilização da infraestrutura de drones/câmeras do laboratório; a especificação técnica de captura (passagens oblíquas) e o pipeline de amostragem de quadros podem ser adiantados independentemente do hardware.
