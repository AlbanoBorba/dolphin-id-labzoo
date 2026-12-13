# DolphinID 🐬

**Ferramenta de identificação automática de botos-pescadores (*Tursiops truncatus*) via foto-identificação de nadadeira dorsal.**

Aplicação desktop local que roda a pipeline de detecção (YOLO-World) e re-identificação (EfficientNet + ArcFace) de maneira acessível, com interface web para revisão dos resultados.

## Funcionalidades

- **Frontend**: Interface web rica estilo Single Page Application (SPA)
- **Modelagem**: Extração de embeddings via ArcFace (PyTorch)
- **Detecção**: Crop automático de nadadeiras via YOLOv8
- **Busca por Similaridade**: Identificação rápida (1-N) utilizando similaridade de cossenos
- **Revisão Visual**: Veja os resultados com Top-5 matches e confirme/corrija as identificações
- **Explorador de Galeria**: Navegue pelos indivíduos conhecidos e suas fotos de referência
- **Espaço Latente**: Visualização interativa 2D do mapa de embeddings com UMAP e Plotly.js
- **Exportação**: Relatórios em CSV e HTML

> **🤖 IA & Agentes (Spec-Kit)**: O projeto contém contexto estruturado para agentes de codificação. Veja a pasta [`docs/`](./docs/) para arquitetura e prompts de contexto (`AGENTS.md`).

## Pré-requisitos

- Python 3.10+
- GPU NVIDIA com ~4GB VRAM (funciona também em CPU, mais lento)
- [uv](https://docs.astral.sh/uv/) instalado

## Setup

### 1. Instalar dependências

```bash
cd dolphin-id
uv sync
```

### 2. Copiar artefatos de ML

Os artefatos (modelo treinado, galeria, pesos YOLO) precisam ser copiados do diretório de treino:

```bash
uv run python scripts/setup_artifacts.py --source ../reId-scripts/train-model-cli
```

Isso copia:
- `best_model_overall.ckpt` → `data/models/`
- `dolphin_gallery.pkl` → `data/gallery/`
- `yolov8x-worldv2.pt` → `data/models/`

### 3. Rodar

```bash
uv run python run.py
```

### 4. Acessar
Abra o navegador em `http://127.0.0.1:8000`

## Uso

1. **Início**: Informe o caminho de uma pasta com fotos e inicie o processamento
2. **Processamento**: Acompanhe o progresso em tempo real
3. **Resultados**: Revise as identificações, confirme ou corrija
4. **Galeria**: Navegue pelos indivíduos conhecidos
5. **Espaço Latente**: Visualize os clusters de embeddings

## Estrutura

```
dolphin-id/
├── docs/                   # Documentação do projeto (Spec-Kit)
├── app/                    # Aplicação FastAPI
│   ├── main.py            # Entry point
│   ├── config.py          # Configuração
│   ├── database.py        # SQLite
│   ├── models/            # Schemas de dados
│   ├── services/          # Lógica de negócio (detecção, identificação, pipeline)
│   ├── routers/           # Endpoints da API
│   └── static/            # Frontend (HTML/CSS/JS)
├── ml/                    # Código de ML (backbone, Lightning module)
├── scripts/               # Scripts de setup
├── data/                  # Dados locais (criado automaticamente)
│   ├── models/            # Checkpoints e pesos 
│   ├── gallery/           # Gallery PKL
│   ├── crops/             # Crops gerados
│   └── db/                # Banco SQLite
├── pyproject.toml         # Dependências (uv)
└── run.py                 # Launcher
```

## Métricas de Avaliação (Status Metodológico — T-09 / Invariante I-4)

Os números abaixo vêm do harness unificado em `reId-scripts` (`results/INDEX.md`) sob **protocolo retrospectivo de desenvolvimento sem vazamento de rajada** (`splits/temporal_split.parquet`, versão `temporal-v1`, hash lógico `6a1aed066d437bf6`): **242 consultas (2025) / 1.140 itens de galeria (≤ 2024)**, **34 indivíduos consultados / 60 na galeria**, **123 encontros de consulta / 386 encontros na galeria**, atribuição provisória `unique`, sem `min_samples` adicional na avaliação, sobre `crops-384`.

| Modelo / Candidato | Top-1 | Top-5 (por crop) | Top-5 (por identidade) | mAP (desfecho primário) | Escopo / Observação metodológica |
|:---|---:|---:|---:|---:|:---|
| **v5 atual (EfficientNet-B0, `center_crop_224`)** | 68,60% | 75,62% | 79,34% | 59,47% | **Exposição confirmada (R-02):** 205/242 consultas e 103/123 encontros participaram do processo antigo de treino/seleção do v5; independência de treino não demonstrada |
| **MiewID-msv3 zero-shot (`resize_direct_440`)** | 71,49% | 82,23% | 84,71% | 40,08% | Baseline fundacional externo; ΔmAP global vs. v5 = `-0,1939` (IC95% `[-0,2550, -0,1285]`) |
| **Baseline clássico (`RootSIFT + LNBNN + RANSAC`)** | 12,81% | 21,07% | 23,55% | 4,15% | Referência sem treino (`T-08`); acima do acaso (`3,49%` mAP), não competitivo |
| **Controle aleatório (seed 42)** | 2,89% | 17,36% | 17,36% | 3,49% | Piso de sanidade de ranking |

> **Ressalvas Metodológicas Obrigatórias (I-4, I-25, I-28, R-02 e R-04):**
> - **Estratificação por exposição (R-04 preliminar, rótulos v1):** a vantagem global de mAP do `v5` concentra-se nas **205 consultas expostas** ao seu processo de treino (`69,60%` vs. `42,48%` do MiewID). Nas **37 consultas não expostas** (20 encontros, 9 IDs), o `v5` caiu para **3,37% mAP / 0,00% Top-1**, enquanto o **MiewID zero-shot** alcançou **26,78% mAP / 45,95% Top-1** (`ΔmAP = +0,2342`, IC95% `[+0,1174, +0,3801]`).
> - **Unidade de Top-K:** o aplicativo `DolphinID` agrega sugestões **por identidade distinta** (máxima similaridade por indivíduo), distinto do Top-K por crop usado historicamente em alguns relatórios.
> - **Limites atuais:** estudo retrospectivo de desenvolvimento (sem teste final reservado `H-07`), mapa de identidades v2 pendente da revisão `H-01 r2`, rejeição *open-set* calibrada pendente de `T-15.1`/`T-15.2`, recall de detecção em campo pendente de `T-16.1`/`T-16.2` (`395/746` fotos sem detecção em `Embarque_01_03_26` a `conf >= 0,15`) e ganho de tempo humano pendente de `T-23`.
> - *Métricas antigas (~88,6% Top-1 / ~95,5% no subset de 9 IDs)* mediam auto-recuperação sobre o próprio conjunto de treino com vazamento de rajada e não devem ser citadas como desempenho operacional.

## Tecnologias

- **Backend**: FastAPI + SQLite + SQLModel
- **Frontend**: HTML/CSS/JS (vanilla)
- **Detecção**: YOLO-World (Zero-Shot)
- **Re-ID**: EfficientNet-B0 + ArcFace + Triplet Loss
- **Matching**: Cosine similarity contra galeria pré-computada
