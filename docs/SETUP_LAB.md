# Guia de Configuração: Computador do Laboratório (DolphinID)

Este guia descreve como configurar, operar e testar o **DolphinID** em um computador local (como a workstation do Laboratório de Zoologia da UDESC) sem depender de infraestrutura em nuvem.

---

## 1. Artefatos Pesados Necessários (Fora do Git)

Transfira os artefatos de ML (via HD externo, rede local ou armazenamento institucional definido em `H-02`) para `dolphin-id/data/`:

```text
dolphin-id/
└── data/
    ├── models/
    │   ├── best_model_overall.ckpt   # Checkpoint v5 (extrator padrão atual)
    │   └── yolov8x-worldv2.pt        # Detector YOLO-World
    └── gallery/
        └── dolphin_gallery.pkl       # Galeria inicial (importada automaticamente no 1º startup)
```

> **Nota sobre o banco SQLite (`data/db/dolphin_id.db`):** na primeira inicialização, o DolphinID importa automaticamente `dolphin_gallery.pkl` para o SQLite. A partir daí, o SQLite passa a ser a **fonte única de verdade** do catálogo, preservando todas as novas fotos revisadas e classificadas entre reinicializações. Migrações aditivas de colunas são aplicadas automaticamente no startup.

---

## 2. Instalação e Testes Automatizados

No PowerShell, dentro da pasta `dolphin-id`:

```powershell
# Instalar dependências de produção
uv sync

# (Opcional — fortemente recomendado em máquinas com GPU NVIDIA)
# Por padrão, o PyPI pode instalar a build CPU-only do PyTorch (~6 s/foto com YOLO-World em CPU).
# Em workstation com GPU NVIDIA (ex.: RTX 3060), instale a build CUDA (~0,4 s/foto):
# uv pip install --upgrade torch torchvision --index-url https://download.pytorch.org/whl/cu124

# Rodar a suíte de testes automatizados (unitários + integração)
uv run --extra test pytest -q
```

---

## 3. Configuração via `.env`

Crie um arquivo `.env` na raiz de `dolphin-id` (todas as variáveis usam o prefixo `DOLPHIN_ID_`):

```env
# Caminho base para resolver as imagens referenciadas pelo PKL inicial (OneDrive com "Sempre manter neste dispositivo")
DOLPHIN_ID_GALLERY_BASE_PATH="C:\Users\<SeuUsuario>\OneDrive\Documentos\Projeto Udesc\pesquisa\reId-scripts\train-model-cli"

# Extrator de Re-ID: "v5" (padrão atual, 512-d, center_crop_224) ou "miewid" (2048-d, resize_direct_440)
DOLPHIN_ID_EXTRACTOR_NAME="v5"

# Opcional: caminho local para snapshot/pesos do MiewID-msv3 quando DOLPHIN_ID_EXTRACTOR_NAME="miewid"
# DOLPHIN_ID_MIEWID_WEIGHTS_PATH="C:\caminho\para\miewid-msv3"

# Limiar de rejeição open-set (deixar comentado/vazio até calibração oficial em T-15.2)
# DOLPHIN_ID_REJECTION_THRESHOLD=0.60

# Parâmetros operacionais de detecção e sugestões
DOLPHIN_ID_YOLO_CONFIDENCE=0.15
DOLPHIN_ID_YOLO_CROP_MIN_CONFIDENCE=0.20
DOLPHIN_ID_TOP_K_MATCHES=5
```

> **Importante (OneDrive):** marque a pasta sincronizada do catálogo como **"Sempre manter neste dispositivo"** para evitar downloads sob demanda durante o processamento.

---

## 4. Operação no Dia a Dia

1. **Iniciar o servidor:**
   ```powershell
   uv run python run.py
   ```
2. **Abrir no navegador:** `http://127.0.0.1:8000`
3. **Processar um embarque:** selecione a pasta de fotos na tela inicial (ou faça upload). O sistema extrai automaticamente hash `image_id`, EXIF (`capture_date`/GPS), lado `L/R`, encontros (`T-03`), recortes YOLO e sugestões Top-K por identidade.
4. **Revisar resultados:**
   - Clique no crop ou na original para ampliar.
   - Confirme o ID sugerido, escolha outro ID, aprove sem classificar (vai para a aba **Não classificados** da Galeria) ou descarte falsos positivos.
   - Crops com razão de aspecto `AR > 3,0` exibem aviso visual de enquadramento alongado para atenção redobrada do revisor.
5. **Atualizar o índice de busca:**
   - Após catalogar ou classificar novas fotos, a tela de **Galeria** exibirá um banner indicando que o índice está desatualizado. Clique em **🔄 Reconstruir Índice** para incorporar imediatamente as novas referências ao matching.
   - Caso troque `DOLPHIN_ID_EXTRACTOR_NAME` (por exemplo, ao adotar `miewid` após `T-13`), a Galeria bloqueará automaticamente a mistura de vetores incompatíveis e oferecerá o botão **⚡ Re-extrair Embeddings** para migrar todo o catálogo com segurança.
6. **Exportar resultados:**
   - Use **📥 Exportar CSV** ou **📄 Relatório HTML** na tela de Resultados. O CSV inclui encontro, lado, status por crop e telemetria de revisão (`rank_of_confirmed`, `review_duration_ms`), **omitindo coordenadas GPS brutas** para preservar a privacidade de fauna (`I-10`). O mapa de avistamentos GPS permanece estritamente local na página de cada indivíduo.
