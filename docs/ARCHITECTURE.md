# Arquitetura do Sistema (DolphinID — v3.1)

Este documento descreve a arquitetura vigente da aplicação **DolphinID**, atualizada após a consolidação do catálogo mutável em SQLite, extração de metadados/encontros (`T-03`), telemetria de revisão humana (`T-23`), extrator plugável (`I-17`) e preparação *open-set* (`I-13`).

## 1. Mapa Macro

O DolphinID opera como um **monólito local de processo único** (FastAPI + SQLite + frontend SPA vanilla), projetado para uso direto por biólogos em workstation de laboratório sem infraestrutura externa (`ADR-001`).

```mermaid
graph TD
    A["Navegador (SPA Vanilla)"] <-->|"HTTP / JSON"| B("Backend FastAPI")

    subgraph DolphinID Local
        B <--> C["app/routers/ (sessions, results, gallery, export, browse)"]
        C <--> D["app/services/ (pipeline, metadata, detection, identification, gallery)"]
        D <-->|"Leitura / Escrita + Migrações Aditivas"| E[("SQLite: dolphin_id.db")]
        D <-->|"Originais / Crops / Pesos"| F["Disco Local: data/"]

        subgraph Pipeline ML
            D -->|"1. Hash SHA-256 + EXIF + Lado L/R + Encontro T-03"| M["metadata.py"]
            M -->|"2. Detecção (YOLO-World, Unicode-safe)"| G["detection.py"]
            G -->|"3. Extrator Plugável (v5 512-d ou MiewID 2048-d, I-17)"| H["identification.py"]
            H -->|"4. Similaridade Cosseno (Top-K por identidade distinta)"| I["gallery.py"]
        end
    end
```

## 2. Fluxo Operacional de uma Sessão

1. **Ingestão e Metadados (`app/services/metadata.py`, `I-3`/`I-6`/`I-7`):**
   - Cada foto recebe `image_id = sha256(bytes)[:16]`.
   - Extração de EXIF (`capture_date`, `gps_lat`, `gps_lon`, dimensões) e parser de lado da nadadeira (`L`/`R`) quando presente no nome do arquivo.
   - Agrupamento automático por encontro (`encounter_id`, regra `T-03`: mesmo dia de calendário, intervalo consecutivo ≤ 15 min e distância GPS ≤ 500 m quando disponível; fallback explícito `encounter_confidence=low` na ausência de EXIF).
2. **Detecção e Recorte (`app/services/detection.py`):**
   - `YOLO-World` (`yolov8x-worldv2.pt`) com leitura/escrita Unicode-safe para caminhos com acentos no Windows.
   - Cada detecção acima de `yolo_crop_min_confidence` gera um `Crop` no banco com `bbox`, `yolo_confidence`, `yolo_class` e `aspect_ratio` (`bbox_w / bbox_h`; crops com `AR > 3,0` exibem aviso visual de enquadramento alongado, sem descarte silencioso).
3. **Extração de Embeddings Plugável (`app/services/identification.py`, `I-17`/`I-28`):**
   - Controlada por `DOLPHIN_ID_EXTRACTOR_NAME`:
     - `v5`: `EfficientNet-B0 + ArcFace`, `512-d`, transformação nativa `center_crop_224`.
     - `miewid`: `conservationxlabs/miewid-msv3`, `2048-d`, transformação nativa `resize_direct_440`.
   - Falha explicitamente em crops ilegíveis (nunca substitui por tensor preto).
4. **Matching e Rejeição (`app/services/gallery.py`, `I-13`/`I-28`):**
   - Busca por similaridade de cosseno contra **todos** os crops classificados compatíveis com o extrator ativo, agregando pelo **máximo por indivíduo distinto** com desempate determinístico (sem truncamento por número de fotos do Top-1).
   - Crops aprovados sem classificação (`individual_label IS NULL`) permanecem no catálogo para curadoria posterior, mas são excluídos do índice de busca.
   - Quando `DOLPHIN_ID_REJECTION_THRESHOLD` estiver calibrado (`T-15.2`), crops abaixo do limiar recebem `is_low_confidence=true` e sinalização visual *"Sem correspondência confiável"* (desligado / `None` por padrão até calibração).
5. **Revisão Humana e Telemetria (`app/routers/results.py`, `T-23`):**
   - Sem auto-confirmação: toda entrada no catálogo passa por decisão humana (`approve`, `classify` ou `reject`).
   - A confirmação grava automaticamente `rank_of_confirmed` (posição 1..K no ranking sugerido, ou `null` se fora do Top-K) e `review_duration_ms`, viabilizando a medição futura de esforço humano (`T-23`).
   - Operações `approve` → `classify` são idempotentes e atualizam o registro no catálogo sem duplicar arquivos.
6. **Fonte Única de Verdade no Catálogo e Privacidade GPS (`I-10`):**
   - Após a importação inicial do `.pkl` legado em banco vazio, o **SQLite** é a fonte única de verdade da galeria e do índice em memória (carregado direto do banco no startup).
   - Cada `CatalogCrop` registra `extractor_name` e `embedding_dim`, impedindo mistura silenciosa de vetores ao trocar de modelo; o endpoint `POST /api/gallery/reextract-embeddings` permite migrar todo o catálogo com um clique.
   - Coordenadas GPS alimentam o **mapa local de avistamentos** (Plotly `scatter` 100% offline na página do indivíduo) e **não** são incluídas nas exportações CSV/HTML compartilháveis (`I-10`).
