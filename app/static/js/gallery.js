/**
 * DolphinID — Gallery explorer & Embedding visualization
 */

let _galleryActiveTab = 'individuals';
let _galleryIndividualsCache = [];
let _gallerySearchQuery = '';
let _umapPollTimer = null;

async function renderGalleryPage(container) {
    container.innerHTML = `
        <div class="loading-screen">
            <div class="loading-spinner"></div>
            <p>Carregando galeria...</p>
        </div>
    `;

    try {
        const [data, indexStatus, unclassifiedData] = await Promise.all([
            apiJson('/api/gallery/individuals'),
            apiJson('/api/gallery/index-status').catch(() => ({ indexed: 0, total_in_db: 0, unclassified_in_db: 0, needs_rebuild: false })),
            apiJson('/api/gallery/catalog/unclassified').catch(() => ({ total: 0, images: [] })),
        ]);

        const totalImages = data.total_images ?? data.individuals.reduce((acc, ind) => acc + (ind.total_images || 0), 0);
        const unclassifiedCount = unclassifiedData.total ?? data.unclassified_count ?? 0;
        _galleryIndividualsCache = data.individuals || [];

        const rebuildBanner = indexStatus.needs_rebuild ? `
            <div class="card mb-6" style="border-left: 4px solid #D97706; background: #FFFBEB;">
                <div class="card-body flex items-center justify-between" style="padding: 12px 20px; gap: 16px; flex-wrap: wrap;">
                    <div>
                        <strong>Índice de busca desatualizado:</strong>
                        ${indexStatus.indexed} vetores no índice atual vs. ${indexStatus.total_in_db} crops classificados no catálogo.
                    </div>
                    <button class="btn btn-primary btn-sm" id="btn-rebuild-index" onclick="triggerRebuildIndex()">
                        🔄 Reconstruir Índice
                    </button>
                </div>
            </div>
        ` : '';

        const incompatibleBanner = (indexStatus.incompatible_in_db || 0) > 0 ? `
            <div class="card mb-6" style="border-left: 4px solid #C44234; background: #FEF2F2;">
                <div class="card-body flex items-center justify-between" style="padding: 12px 20px; gap: 16px; flex-wrap: wrap;">
                    <div>
                        <strong>Troca de extrator detectada (${indexStatus.extractor_name || 'ativo'}):</strong>
                        ${indexStatus.incompatible_in_db} crop(s) no catálogo foram extraídos com outro modelo e ficaram fora do índice para evitar mistura de espaços vetoriais.
                    </div>
                    <button class="btn btn-danger btn-sm" onclick="triggerReextractEmbeddings()">
                        ⚡ Re-extrair Embeddings
                    </button>
                </div>
            </div>
        ` : '';

        container.innerHTML = `
            <div class="page-header">
                <div class="flex items-center justify-between" style="flex-wrap:wrap;gap:12px;">
                    <div>
                        <h1 class="page-title">Galeria de Indivíduos</h1>
                        <p class="page-subtitle">
                            ${data.total_individuals} indivíduos conhecidos · ${totalImages} fotos no catálogo
                            · Índice ativo (${indexStatus.extractor_name || 'v5'}): ${indexStatus.indexed}/${indexStatus.total_in_db} crops classificados
                        </p>
                    </div>
                    <div class="flex gap-2">
                        <button class="btn ${_galleryActiveTab === 'individuals' ? 'btn-primary' : 'btn-secondary'} btn-sm"
                                onclick="_switchGalleryTab('individuals')">
                            🐬 Indivíduos (${data.total_individuals})
                        </button>
                        <button class="btn ${_galleryActiveTab === 'unclassified' ? 'btn-primary' : 'btn-secondary'} btn-sm"
                                onclick="_switchGalleryTab('unclassified')">
                            🏷️ Não classificados (${unclassifiedCount})
                        </button>
                        <button class="btn btn-ghost btn-sm" onclick="triggerRebuildIndex()" title="Reconstruir índice a partir do banco SQLite">
                            🔄 Rebuild
                        </button>
                    </div>
                </div>
            </div>

            ${incompatibleBanner}
            ${rebuildBanner}

            ${_galleryActiveTab === 'individuals' ? `
                <div class="gallery-search-bar mb-4" style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
                    <input type="search"
                           id="gallery-search-input"
                           class="form-input"
                           value="${_gallerySearchQuery.replace(/"/g, '&quot;')}"
                           placeholder="🔍 Filtrar indivíduo (ex.: #10, #23)..."
                           oninput="_filterGalleryIndividuals(this.value)"
                           style="width: 100%; max-width: 340px;">
                    <span id="gallery-search-count" class="text-muted" style="font-size:0.85rem;"></span>
                </div>
            ` : ''}

            <div id="gallery-tab-content">
                ${_galleryActiveTab === 'unclassified'
                    ? _renderUnclassifiedGrid(unclassifiedData.images || [])
                    : _renderIndividualsGrid(_getFilteredIndividuals())
                }
            </div>
        `;
        if (_galleryActiveTab === 'individuals') {
            _updateGallerySearchCount();
        }
    } catch (err) {
        container.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">📷</div>
                <div class="empty-state-text">Galeria não disponível</div>
                <p class="text-muted">${err.message}</p>
                <p class="text-muted mt-4">Execute <code class="font-mono">python scripts/setup_artifacts.py</code> para configurar os artefatos.</p>
            </div>
        `;
    }
}

function _switchGalleryTab(tab) {
    _galleryActiveTab = tab;
    const app = document.getElementById('app');
    if (app) renderGalleryPage(app);
}

function _getFilteredIndividuals() {
    const q = (_gallerySearchQuery || '').trim().toLowerCase();
    if (!q) return _galleryIndividualsCache;
    return _galleryIndividualsCache.filter(ind => {
        const label = (ind.label || '').toLowerCase();
        const nick = (ind.nickname || '').toLowerCase();
        return label.includes(q) || nick.includes(q);
    });
}

function _updateGallerySearchCount() {
    const el = document.getElementById('gallery-search-count');
    if (!el) return;
    const q = (_gallerySearchQuery || '').trim();
    if (!q) {
        el.textContent = '';
        return;
    }
    const filtered = _getFilteredIndividuals();
    el.textContent = `Exibindo ${filtered.length} de ${_galleryIndividualsCache.length} indivíduos`;
}

function _filterGalleryIndividuals(value) {
    _gallerySearchQuery = value || '';
    const tabContent = document.getElementById('gallery-tab-content');
    if (tabContent && _galleryActiveTab === 'individuals') {
        tabContent.innerHTML = _renderIndividualsGrid(_getFilteredIndividuals());
        _updateGallerySearchCount();
    }
}

function _escapeHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function _renderIndividualsGrid(individuals) {
    if (!individuals.length) {
        const emptyText = (_gallerySearchQuery || '').trim()
            ? `Nenhum indivíduo corresponde a "${_escapeHtml(_gallerySearchQuery.trim())}"`
            : 'Nenhum indivíduo catalogado ainda';
        return `<div class="empty-state"><div class="empty-state-text">${emptyText}</div></div>`;
    }
    return `
        <div class="gallery-grid">
            ${individuals.map(ind => `
                <div class="gallery-card" onclick="navigate('#/gallery/individual?label=${encodeURIComponent(ind.label)}')">
                    <img class="gallery-card-image"
                         src="${ind.sample_image_url || `/api/gallery/individuals/${encodeURIComponent(ind.label)}/image/0`}"
                         alt="${ind.label}"
                         onerror="this.style.display='none'; this.nextElementSibling.style.display='flex';"
                         loading="lazy">
                    <div style="display:none; width:100%; height:200px; align-items:center; justify-content:center; background:var(--border-light); color:var(--text-muted); font-size:3rem;">
                        🐬
                    </div>
                    <div class="gallery-card-body">
                        <div class="gallery-card-title">${ind.label}</div>
                        <div class="gallery-card-meta">${ind.total_images} fotos na galeria</div>
                    </div>
                </div>
            `).join('')}
        </div>
    `;
}

function _renderUnclassifiedGrid(images) {
    if (!images.length) {
        return `
            <div class="empty-state">
                <div class="empty-state-icon">✅</div>
                <div class="empty-state-text">Nenhuma foto aguardando classificação</div>
                <p class="text-muted">Crops aprovados sem ID durante a revisão aparecem aqui para classificação posterior.</p>
            </div>
        `;
    }
    return `
        <div class="gallery-grid" style="grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));">
            ${images.map(img => `
                <div class="gallery-card">
                    <img class="gallery-card-image"
                         src="/api/gallery/catalog/images/${img.id}/original"
                         alt="Catalog #${img.id}"
                         style="height:180px;"
                         loading="lazy">
                    <div class="gallery-card-body">
                        <div class="gallery-card-meta" style="margin-bottom:6px;">
                            ${img.encounter_id ? `<span>${img.encounter_id}</span> · ` : ''}
                            ${img.capture_date ? formatDate(img.capture_date) : `Adicionada ${formatDate(img.added_at)}`}
                        </div>
                        <button class="btn btn-primary btn-sm" style="width:100%;" onclick="promptClassifyCatalogImage(${img.id})">
                            🏷️ Atribuir ID...
                        </button>
                    </div>
                </div>
            `).join('')}
        </div>
    `;
}

async function promptClassifyCatalogImage(imageId) {
    const label = prompt('Digite o ID do indivíduo (ex: #5 ou novo código):');
    if (!label || !label.trim()) return;
    try {
        await apiJson(`/api/gallery/catalog/images/${imageId}/classify`, {
            method: 'POST',
            body: JSON.stringify({ individual_label: label.trim() }),
        });
        showToast(`Imagem classificada como ${label.trim()}. Clique em Rebuild para atualizar o índice.`, 'success');
        const app = document.getElementById('app');
        if (app) await renderGalleryPage(app);
    } catch (err) {
        showToast('Erro ao classificar imagem: ' + err.message, 'error');
    }
}

async function triggerRebuildIndex() {
    try {
        const res = await apiJson('/api/gallery/rebuild-index', { method: 'POST' });
        showToast(`Índice reconstruído: ${res.stats.total_entries} vetores (${res.stats.total_individuals} indivíduos)`, 'success');
        await updateSystemStatus();
        const app = document.getElementById('app');
        if (app) await renderGalleryPage(app);
    } catch (err) {
        showToast('Erro ao reconstruir índice: ' + err.message, 'error');
    }
}

async function triggerReextractEmbeddings() {
    if (!confirm('Re-extrair todos os embeddings do catálogo com o extrator ativo? Isso pode levar alguns minutos dependendo do tamanho do catálogo.')) return;
    try {
        showToast('Re-extraindo embeddings do catálogo...', 'info');
        const res = await apiJson('/api/gallery/reextract-embeddings', { method: 'POST' });
        showToast(`Re-extração concluída (${res.extractor_name}): ${res.updated_crops} atualizados, ${res.failed_crops} falhas.`, 'success');
        await updateSystemStatus();
        const app = document.getElementById('app');
        if (app) await renderGalleryPage(app);
    } catch (err) {
        showToast('Erro ao re-extrair embeddings: ' + err.message, 'error');
    }
}

async function renderIndividualPage(container, params) {
    const label = params.get('label');
    if (!label) {
        navigate('#/gallery');
        return;
    }

    container.innerHTML = `
        <div class="loading-screen">
            <div class="loading-spinner"></div>
            <p>Carregando fotos de ${label}...</p>
        </div>
    `;

    try {
        const data = await apiJson(`/api/gallery/individuals/${encodeURIComponent(label)}`);

        // Combine PKL and Catalog images into a unified list
        const allImages = [
            ...(data.pkl_images || []).map(img => ({
                url: `/api/gallery/individuals/${encodeURIComponent(label)}/image/${img.index}`,
                source: 'PKL',
                meta: `Crop ${img.index}`
            })),
            ...(data.catalog_images || []).map(img => ({
                url: `/api/gallery/catalog/images/${img.catalog_image_id}/original`,
                source: 'Catálogo',
                meta: 'Original'
            }))
        ];

        const imageUrls = allImages.map(img => img.url);

        const gpsSightings = data.gps_sightings || [];
        const gpsSection = gpsSightings.length > 0 ? `
            <div class="card mb-6">
                <div class="card-header">
                    <h2>🗺️ Mapa Local de Avistamentos (GPS)</h2>
                    <span class="badge badge-completed">${gpsSightings.length} ponto(s) georreferenciado(s) · 100% local (I-10)</span>
                </div>
                <div class="card-body">
                    <div id="individual-gps-map" style="width:100%; height:340px;"></div>
                </div>
            </div>
        ` : `
            <div class="card mb-6" style="background:var(--surface);">
                <div class="card-body" style="padding: 12px 20px;">
                    <span class="text-muted" style="font-size:0.85rem;">
                        🗺️ Sem coordenadas GPS registradas para este indivíduo ainda. Novas fotos catalogadas com EXIF GPS aparecerão automaticamente neste mapa local.
                    </span>
                </div>
            </div>
        `;

        container.innerHTML = `
            <div class="page-header">
                <div class="flex items-center justify-between">
                    <div>
                        <h1 class="page-title">Indivíduo ${data.label}</h1>
                        <p class="page-subtitle">${data.total_images} fotos na galeria de referência · Clique para ampliar</p>
                    </div>
                    <button class="btn btn-ghost" onclick="navigate('#/gallery')">← Voltar à Galeria</button>
                </div>
            </div>

            ${gpsSection}

            <div class="gallery-grid" style="grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));">
                ${allImages.map((img, i) => `
                    <div class="gallery-card gallery-card-clickable" onclick="openGalleryLightbox(${JSON.stringify(imageUrls).replace(/"/g, '&quot;')}, ${i}, '${data.label.replace(/'/g, "\\'")}')">
                        <div class="gallery-card-image-wrapper">
                            <img class="gallery-card-image" 
                                 src="${img.url}"
                                 alt="${label} - ${i}"
                                 onerror="this.style.display='none'"
                                 loading="lazy"
                                 style="height: 180px;">
                            <div class="gallery-card-overlay">
                                <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/></svg>
                            </div>
                        </div>
                        <div class="gallery-card-body" style="padding: 8px 12px; display: flex; justify-content: space-between; align-items: center;">
                            <div class="gallery-card-meta">Foto ${i + 1}</div>
                            <div class="badge badge-completed" style="font-size: 0.65rem;">${img.source}</div>
                        </div>
                    </div>
                `).join('')}
            </div>
        `;

        if (gpsSightings.length > 0 && typeof Plotly !== 'undefined') {
            _renderLocalGpsMap('individual-gps-map', gpsSightings, data.label);
        }
    } catch (err) {
        container.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">❌</div>
                <div class="empty-state-text">Indivíduo não encontrado: ${label}</div>
                <button class="btn btn-primary mt-6" onclick="navigate('#/gallery')">Voltar à Galeria</button>
            </div>
        `;
    }
}

async function renderEmbeddingsPage(container) {
    const cfg = await apiJson('/api/config').catch(() => ({ extractor_name: 'v5', embedding_dim: 512 }));
    container.innerHTML = `
        <div class="page-header">
            <h1 class="page-title">Espaço Latente</h1>
            <p class="page-subtitle">Projeção UMAP dos embeddings (${cfg.extractor_name || 'v5'}, ${cfg.embedding_dim || 512} dimensões → 2D). Cada ponto é uma foto, colorida pelo indivíduo. Clique em um ponto para ver a foto.</p>
        </div>

        <div class="card">
            <div class="card-header">
                <h2>Projeção UMAP dos Embeddings da Galeria</h2>
                <div class="embedding-stats" id="embedding-stats"></div>
            </div>
            <div class="card-body">
                <div id="embedding-loading" class="loading-screen">
                    <div class="loading-spinner"></div>
                    <p>Carregando mapa de embeddings...</p>
                </div>
                <div id="plotly-container" class="plotly-container hidden"></div>
            </div>
        </div>
    `;

    // Auto-load the embedding map
    await _loadEmbeddingPlotly();
}

async function _loadEmbeddingPlotly() {
    if (_umapPollTimer) {
        clearTimeout(_umapPollTimer);
        _umapPollTimer = null;
    }

    const loadingEl = document.getElementById('embedding-loading');
    const plotContainer = document.getElementById('plotly-container');
    const statsEl = document.getElementById('embedding-stats');
    if (!loadingEl || !plotContainer) return;

    try {
        const data = await apiJson('/api/gallery/embedding-map');

        if (data.status === 'computing') {
            if (statsEl) {
                statsEl.innerHTML = `<span class="badge badge-processing">Calculando UMAP 2D em segundo plano...</span>`;
            }
            loadingEl.innerHTML = `
                <div class="loading-screen">
                    <div class="loading-spinner"></div>
                    <p>Calculando projeção UMAP 2D em segundo plano...</p>
                    <p class="text-muted" style="font-size: 0.85rem;">Atualizando automaticamente em instantes.</p>
                </div>
            `;
            _umapPollTimer = setTimeout(() => {
                if (window.location.hash === '#/embeddings') {
                    _loadEmbeddingPlotly();
                }
            }, 2500);
            return;
        }

        if (!data.points || data.points.length === 0) {
            loadingEl.innerHTML = `
                <div class="empty-state">
                    <div class="empty-state-icon">🌐</div>
                    <div class="empty-state-text">Sem dados para visualizar</div>
                    <p class="text-muted">Carregue uma galeria com embeddings primeiro.</p>
                </div>
            `;
            return;
        }

        // Show stats
        if (statsEl) {
            statsEl.innerHTML = `
                <span class="badge badge-completed">${data.total_points} pontos · ${data.unique_labels.length} indivíduos</span>
            `;
        }

        // Group points by label for separate Plotly traces
        const grouped = {};
        data.points.forEach(p => {
            if (!grouped[p.label]) grouped[p.label] = { x: [], y: [], urls: [], label: p.label };
            grouped[p.label].x.push(p.x);
            grouped[p.label].y.push(p.y);
            grouped[p.label].urls.push(p.image_url);
        });

        // Generate colors
        const labels = data.unique_labels;
        const traces = labels.map((label, i) => {
            const hue = (i * 360 / labels.length) % 360;
            const color = `hsl(${hue}, 65%, 50%)`;
            const g = grouped[label];
            return {
                x: g.x,
                y: g.y,
                mode: 'markers',
                type: 'scattergl',
                name: label,
                text: g.urls,
                customdata: g.urls,
                marker: {
                    size: 8,
                    color: color,
                    opacity: 0.75,
                    line: { width: 1, color: 'rgba(255,255,255,0.6)' },
                },
                hovertemplate: `<b>${label}</b><br>x: %{x:.2f}<br>y: %{y:.2f}<extra></extra>`,
            };
        });

        const layout = {
            font: { family: "'Inter', sans-serif", color: '#1D2D44' },
            paper_bgcolor: 'rgba(0,0,0,0)',
            plot_bgcolor: '#F7F8FA',
            margin: { t: 20, r: 20, b: 50, l: 50 },
            xaxis: {
                title: 'UMAP 1',
                gridcolor: '#E2E8F0',
                zerolinecolor: '#E2E8F0',
            },
            yaxis: {
                title: 'UMAP 2',
                gridcolor: '#E2E8F0',
                zerolinecolor: '#E2E8F0',
            },
            legend: {
                title: { text: 'Indivíduos' },
                itemsizing: 'constant',
                font: { size: 11 },
                bgcolor: 'rgba(255,255,255,0.85)',
                bordercolor: '#E2E8F0',
                borderwidth: 1,
            },
            dragmode: 'zoom',
            hovermode: 'closest',
            height: 600,
        };

        const config = {
            responsive: true,
            displaylogo: false,
            modeBarButtonsToRemove: ['sendDataToCloud', 'autoScale2d'],
            toImageButtonOptions: {
                format: 'png',
                filename: 'dolphinid_embedding_map',
                scale: 2,
            },
        };

        // Hide loading, show plot
        loadingEl.classList.add('hidden');
        plotContainer.classList.remove('hidden');

        Plotly.newPlot(plotContainer, traces, layout, config);

        // Click event: open the dolphin photo in a lightbox
        plotContainer.on('plotly_click', (eventData) => {
            if (eventData.points && eventData.points.length > 0) {
                const point = eventData.points[0];
                const imageUrl = point.customdata;
                const label = point.data.name;
                if (imageUrl) {
                    _openEmbeddingPhotoModal(imageUrl, label);
                }
            }
        });

    } catch (err) {
        loadingEl.innerHTML = `
            <div class="empty-state">
                <div class="empty-state-icon">❌</div>
                <div class="empty-state-text">Erro ao carregar embeddings</div>
                <p class="text-muted">${err.message}</p>
            </div>
        `;
    }
}

/**
 * Open a modal overlay showing the dolphin photo for a clicked embedding point.
 */
function _openEmbeddingPhotoModal(imageUrl, label) {
    // Remove any existing modal
    const existing = document.getElementById('embedding-photo-modal');
    if (existing) existing.remove();

    const overlay = document.createElement('div');
    overlay.id = 'embedding-photo-modal';
    overlay.className = 'embedding-modal-overlay';
    overlay.onclick = (e) => {
        if (e.target === overlay) overlay.remove();
    };

    overlay.innerHTML = `
        <div class="embedding-modal-content" onclick="event.stopPropagation()">
            <div class="embedding-modal-header">
                <span class="embedding-modal-title">Indivíduo ${label}</span>
                <button class="lightbox-close-btn" onclick="document.getElementById('embedding-photo-modal').remove()">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
                </button>
            </div>
            <div class="embedding-modal-body">
                <img src="${imageUrl}" alt="${label}" class="embedding-modal-img"
                     onerror="this.style.display='none'; this.nextElementSibling.style.display='flex';">
                <div class="embedding-modal-fallback" style="display:none;">
                    <span>🐬</span>
                    <p>Imagem não disponível</p>
                </div>
            </div>
            <div class="embedding-modal-footer">
                <button class="btn btn-primary btn-sm" onclick="navigate('#/gallery/individual?label=${encodeURIComponent(label)}'); document.getElementById('embedding-photo-modal').remove();">
                    Ver todas as fotos de ${label}
                </button>
                <span class="text-muted" style="font-size: 0.8rem;">ESC para fechar</span>
            </div>
        </div>
    `;

    document.body.appendChild(overlay);

    // ESC to close
    const escHandler = (e) => {
        if (e.key === 'Escape') {
            overlay.remove();
            document.removeEventListener('keydown', escHandler);
        }
    };
    document.addEventListener('keydown', escHandler);
}


// --- Gallery Lightbox with navigation ---

let _galleryLightbox = { urls: [], index: 0, label: '', overlay: null };

function openGalleryLightbox(urls, startIndex, label) {
    _galleryLightbox = { urls, index: startIndex, label, overlay: null };
    _renderGalleryLightbox();
}

function _renderGalleryLightbox() {
    // Remove existing
    if (_galleryLightbox.overlay) {
        _galleryLightbox.overlay.remove();
    }

    const { urls, index, label } = _galleryLightbox;
    const total = urls.length;
    const src = urls[index];
    const hasPrev = index > 0;
    const hasNext = index < total - 1;

    const overlay = document.createElement('div');
    overlay.className = 'lightbox-overlay';
    overlay.onclick = (e) => {
        if (e.target === overlay) _closeGalleryLightbox();
    };

    overlay.innerHTML = `
        <div class="lightbox-content lightbox-gallery" onclick="event.stopPropagation()">
            <div class="lightbox-header">
                <span class="lightbox-title">${label} · Foto ${index + 1} de ${total}</span>
                <button class="lightbox-close-btn" onclick="_closeGalleryLightbox()">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
                </button>
            </div>
            <div class="lightbox-body">
                ${hasPrev ? `
                    <button class="lightbox-nav lightbox-nav-prev" onclick="_galleryLightboxNav(-1)">
                        <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="15 18 9 12 15 6"/></svg>
                    </button>
                ` : ''}
                <img src="${src}" alt="${label} - ${index + 1}" class="lightbox-img" style="max-width: 85vw; max-height: 80vh;">
                ${hasNext ? `
                    <button class="lightbox-nav lightbox-nav-next" onclick="_galleryLightboxNav(1)">
                        <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="9 18 15 12 9 6"/></svg>
                    </button>
                ` : ''}
            </div>
            <div class="lightbox-footer">
                <span class="text-muted" style="font-size: 0.8rem; color: rgba(255,255,255,0.5);">
                    ← → para navegar · ESC para fechar
                </span>
            </div>
        </div>
    `;

    document.body.appendChild(overlay);
    _galleryLightbox.overlay = overlay;

    // Keyboard navigation
    document.addEventListener('keydown', _galleryLightboxKeyHandler);
}

function _galleryLightboxNav(delta) {
    const newIndex = _galleryLightbox.index + delta;
    if (newIndex >= 0 && newIndex < _galleryLightbox.urls.length) {
        _galleryLightbox.index = newIndex;
        _renderGalleryLightbox();
    }
}

function _closeGalleryLightbox() {
    if (_galleryLightbox.overlay) {
        _galleryLightbox.overlay.remove();
        _galleryLightbox.overlay = null;
    }
    document.removeEventListener('keydown', _galleryLightboxKeyHandler);
}

function _renderLocalGpsMap(containerId, sightings, label) {
    const el = document.getElementById(containerId);
    if (!el) return;

    const lons = sightings.map(s => s.lon);
    const lats = sightings.map(s => s.lat);
    const texts = sightings.map(s => {
        const dt = s.capture_date ? formatDate(s.capture_date) : 'Data desconhecida';
        const enc = s.encounter_id || 'Sem encontro';
        const side = s.side ? ` · Lado ${s.side}` : '';
        return `<b>${label}</b><br>${dt}${side}<br>${enc}<br>Lat: ${s.lat.toFixed(5)}, Lon: ${s.lon.toFixed(5)}`;
    });
    const urls = sightings.map(s => s.image_url);

    const trace = {
        x: lons,
        y: lats,
        mode: 'markers+lines',
        type: 'scatter',
        name: label,
        text: texts,
        customdata: urls,
        line: { color: 'rgba(27, 107, 147, 0.35)', width: 1.5, dash: 'dot' },
        marker: { size: 11, color: '#0A3D62', line: { width: 2, color: '#FFFFFF' } },
        hovertemplate: '%{text}<extra></extra>',
    };

    const layout = {
        font: { family: "'Inter', sans-serif", color: '#1D2D44' },
        paper_bgcolor: 'rgba(0,0,0,0)',
        plot_bgcolor: '#F0F7FA',
        margin: { t: 16, r: 20, b: 48, l: 64 },
        xaxis: { title: 'Longitude (°)', gridcolor: '#D7E6EE', zeroline: false },
        yaxis: { title: 'Latitude (°)', gridcolor: '#D7E6EE', zeroline: false, scaleanchor: 'x', scaleratio: 1 },
        hovermode: 'closest',
        height: 320,
    };

    Plotly.newPlot(el, [trace], layout, { responsive: true, displaylogo: false });
    el.on('plotly_click', (eventData) => {
        if (eventData.points && eventData.points.length > 0) {
            const url = eventData.points[0].customdata;
            if (url) _openEmbeddingPhotoModal(url, label);
        }
    });
}

function _galleryLightboxKeyHandler(e) {
    if (e.key === 'ArrowLeft') {
        e.preventDefault();
        _galleryLightboxNav(-1);
    } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        _galleryLightboxNav(1);
    } else if (e.key === 'Escape') {
        _closeGalleryLightbox();
    }
}
