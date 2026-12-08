/* ============================================================================
 * NucleoStudio - webui/app.js
 * pywebview js_api と fornac を統合した 4タブフロントエンド制御
 * ============================================================================ */
(function () {
    "use strict";

    const ROI_PALETTE = ["#f59e0b", "#0ea5e9", "#10b981", "#a855f7", "#ef4444", "#14b8a6"];

    const state = {
        initialized: false,
        appInfo: null,
        primer: {
            running: false,
            jobId: null,
            params: {
                dna_conc: 200.0,
                mv_conc: 50.0,
                dv_conc: 2.0,
                dntp_conc: 0.4,
                structure_engine_mode: "auto",
                structure_temp_c: 55.0,
            },
            lastResult: null,
            selectedStructIndex: -1,
        },
        pcrSim: {
            designedStages: null,
            lastLogText: "",
            lastFinalProduct: "",
        },
        rna: {
            running: false,
            jobId: null,
            complexMode: "single",
            roiQueries: [],
            matchedRois: [],
            lastResult: null,
            activeFold: null, // 準最適クリックで切替可能
        },
        update: {
            info: null,
            downloading: false,
            jobId: null,
        },
    };

    const $ = (id) => document.getElementById(id);
    const api = () => window.pywebview && window.pywebview.api;

    function escapeHtml(str) {
        return String(str || "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function formatInlineMarkdown(rawLine) {
        let out = escapeHtml(rawLine);
        const tokens = [];
        const stash = (html) => {
            const token = "\u0000MD" + tokens.length + "\u0000";
            tokens.push(html);
            return token;
        };

        // 1. インラインコード退避
        out = out.replace(/`([^`]+)`/g, (_m, code) => stash("<code>" + code + "</code>"));

        // 2. Markdown リンク [text](https://...) (http/https のみ許可)
        out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_m, label, url) => {
            return stash('<a href="#" class="md-ext-link" data-external-url="' + url + '">' + label + "</a>");
        });

        // 3. 裸の URL (https://... / http://...)
        out = out.replace(/(https?:\/\/[^\s<]+)/g, (url) => {
            const cleaned = url.replace(/[.,;:!?)]+$/, "");
            const trail = url.slice(cleaned.length);
            if (!cleaned) return url;
            return stash('<a href="#" class="md-ext-link" data-external-url="' + cleaned + '">' + cleaned + "</a>") + trail;
        });

        // 4. 太字・取り消し線・斜体
        out = out.replace(/\*\*([^*]+?)\*\*/g, "<strong>$1</strong>");
        out = out.replace(/__([^_]+?)__/g, "<strong>$1</strong>");
        out = out.replace(/~~([^~]+?)~~/g, "<del>$1</del>");
        out = out.replace(/(^|[^\*])\*([^*\s][^*]*?)\*/g, "$1<em>$2</em>");

        // 5. トークン復元
        out = out.replace(/\u0000MD(\d+)\u0000/g, (_m, idx) => tokens[Number(idx)] || "");
        return out;
    }

    function renderSafeMarkdown(rawText) {
        const normalized = String(rawText || "").replace(/\r\n?/g, "\n").trim();
        if (!normalized) {
            return '<p class="md-empty">(リリースノートはありません)</p>';
        }

        const lines = normalized.split("\n");
        const blocks = [];
        let inCode = false;
        let codeLines = [];
        let listType = null;
        let listItems = [];
        let paraLines = [];
        let quoteLines = [];

        const flushPara = () => {
            if (paraLines.length === 0) return;
            blocks.push("<p>" + paraLines.join("<br />") + "</p>");
            paraLines = [];
        };
        const flushList = () => {
            if (!listType || listItems.length === 0) return;
            blocks.push("<" + listType + ">" + listItems.join("") + "</" + listType + ">");
            listType = null;
            listItems = [];
        };
        const flushQuote = () => {
            if (quoteLines.length === 0) return;
            blocks.push("<blockquote>" + quoteLines.join("<br />") + "</blockquote>");
            quoteLines = [];
        };
        const flushTextBlocks = () => {
            flushPara();
            flushList();
            flushQuote();
        };

        for (let i = 0; i < lines.length; i++) {
            const line = lines[i];
            if (/^\s*```/.test(line)) {
                if (inCode) {
                    blocks.push("<pre><code>" + codeLines.join("\n") + "</code></pre>");
                    codeLines = [];
                    inCode = false;
                } else {
                    flushTextBlocks();
                    inCode = true;
                }
                continue;
            }
            if (inCode) {
                codeLines.push(escapeHtml(line));
                continue;
            }

            if (!line.trim()) {
                flushTextBlocks();
                continue;
            }
            if (/^\s*(?:---|\*\*\*|___)\s*$/.test(line)) {
                flushTextBlocks();
                blocks.push("<hr />");
                continue;
            }
            const headingMatch = line.match(/^\s*(#{1,4})\s+(.+)$/);
            if (headingMatch) {
                flushTextBlocks();
                const level = headingMatch[1].length;
                blocks.push("<h" + level + ">" + formatInlineMarkdown(headingMatch[2].trim()) + "</h" + level + ">");
                continue;
            }
            const quoteMatch = line.match(/^\s*>\s?(.*)$/);
            if (quoteMatch) {
                flushPara();
                flushList();
                quoteLines.push(formatInlineMarkdown(quoteMatch[1]));
                continue;
            }
            const ulMatch = line.match(/^\s*[-*+]\s+(.+)$/);
            if (ulMatch) {
                flushPara();
                flushQuote();
                if (listType !== "ul") {
                    flushList();
                    listType = "ul";
                }
                listItems.push("<li>" + formatInlineMarkdown(ulMatch[1]) + "</li>");
                continue;
            }
            const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
            if (olMatch) {
                flushPara();
                flushQuote();
                if (listType !== "ol") {
                    flushList();
                    listType = "ol";
                }
                listItems.push("<li>" + formatInlineMarkdown(olMatch[1]) + "</li>");
                continue;
            }

            flushList();
            flushQuote();
            paraLines.push(formatInlineMarkdown(line.trim()));
        }

        if (inCode) {
            blocks.push("<pre><code>" + codeLines.join("\n") + "</code></pre>");
        }
        flushTextBlocks();
        return blocks.join("\n");
    }

    async function copyToClipboard(text) {
        if (!text) return;
        try {
            if (navigator.clipboard && navigator.clipboard.writeText) {
                await navigator.clipboard.writeText(text);
                return;
            }
        } catch (_e) {
            // fallback below
        }
        if (api() && typeof api().write_clipboard_text === "function") {
            try {
                const r = await api().write_clipboard_text(text);
                if (r && r.ok) return;
            } catch (_e2) {
                // fallback below
            }
        }
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
    }

    async function readFromClipboard() {
        if (api() && typeof api().read_clipboard_text === "function") {
            try {
                const res = await api().read_clipboard_text();
                if (res && res.ok) return res.text || "";
            } catch (_e) {
                // fallback below
            }
        }
        try {
            if (navigator.clipboard && navigator.clipboard.readText) {
                return await navigator.clipboard.readText();
            }
        } catch (_e2) {
            // ignore
        }
        return "";
    }

    function flashCopyButton(btnEl, copiedLabel) {
        if (!btnEl) return;
        if (!btnEl.dataset.origText) {
            btnEl.dataset.origText = btnEl.textContent;
        }
        if (btnEl._copyTimer) {
            clearTimeout(btnEl._copyTimer);
        }
        btnEl.textContent = copiedLabel || "✔ コピーしました";
        btnEl.classList.add("btn-copied");
        btnEl._copyTimer = setTimeout(() => {
            btnEl.textContent = btnEl.dataset.origText || "結果をコピー";
            btnEl.classList.remove("btn-copied");
            btnEl._copyTimer = null;
        }, 1800);
    }

    function showErrorModal(title, message) {
        $("err-modal-title").textContent = title || "エラー";
        $("err-modal-text").value = String(message || "");
        const copyBtn = $("err-modal-copy");
        if (copyBtn && copyBtn.dataset.origText) {
            copyBtn.textContent = copyBtn.dataset.origText;
            copyBtn.classList.remove("btn-copied");
        }
        openModal("modal-error");
    }

    // ========================================================================
    // 初期化 & ヘッダ / モーダル共通制御
    // ========================================================================
    async function initApp() {
        if (state.initialized || !api()) return;
        state.initialized = true;

        bindNavigation();
        bindModals();
        bindContextMenu();
        bindSplitters();
        bindPrimerTab();
        bindSeqUtilTab();
        bindPcrSimTab();
        bindRnaTab();

        await refreshAppInfo();
        checkUpdates(true);

        window.addEventListener("resize", () => {
            if ($("pv-sub-struct").classList.contains("active")) {
                window.NucleoFornac.resize($("pv-fornac-container"));
            }
            if ($("pv-sub-map").classList.contains("active") && state.primer.lastResult) {
                renderPrimerMapViews(state.primer.lastResult.vis_data);
            }
            if ($("rna-sub-2d").classList.contains("active")) {
                window.NucleoFornac.resize($("rna-fornac-container"));
            }
            if ($("rna-sub-access").classList.contains("active")) {
                drawAccessibilityGraph();
            }
            if ($("rna-sub-dotplot").classList.contains("active")) {
                drawDotPlot();
            }
        });
    }

    async function refreshAppInfo() {
        const info = await api().get_app_info();
        state.appInfo = info;
        $("app-version").textContent = "v" + info.version;
        document.title = "NucleoStudio v" + info.version;

        state.primer.params.structure_engine_mode = info.config.primer_structure_engine || "auto";
        state.primer.params.structure_temp_c = info.config.primer_structure_temp_c || 55.0;

        updateHeaderRnaStatus(info.rnastructure);
    }

    function updateHeaderRnaStatus(st) {
        const badge = $("hdr-rnastructure-badge");
        if (!badge) return;
        if (st && st.available) {
            const verSuffix = st.version ? " v" + st.version : "";
            if (st.fallback_warning) {
                badge.className = "badge badge-warn";
                badge.textContent = "RNAstructure" + verSuffix + " (指定無効・自動検出)";
                badge.title = st.fallback_warning + "\n使用中: " + (st.exe_dir || "");
            } else if (st.using_configured_dir) {
                badge.className = "badge badge-ok";
                badge.textContent = "RNAstructure" + verSuffix + " (指定)";
                badge.title = "指定フォルダを使用中: " + (st.exe_dir || "");
            } else {
                badge.className = "badge badge-ok";
                badge.textContent = "RNAstructure" + verSuffix + " (自動検出)";
                badge.title = "自動検出パスを使用中: " + (st.exe_dir || "");
            }
        } else {
            badge.className = "badge badge-warn";
            badge.textContent = "RNAstructure 未設定";
            badge.title = (st && st.message) || "外部ツール設定から RNAstructure のフォルダを指定してください。";
        }
    }

    function bindNavigation() {
        document.querySelectorAll(".main-tab-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                const target = btn.getAttribute("data-tab");
                document.querySelectorAll(".main-tab-btn").forEach((b) => b.classList.remove("active"));
                document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
                btn.classList.add("active");
                $("tab-" + target).classList.add("active");

                if (target === "primer") {
                    if ($("pv-sub-struct").classList.contains("active")) {
                        renderSelectedPrimerStructure();
                    } else if (state.primer.lastResult) {
                        renderPrimerMapViews(state.primer.lastResult.vis_data);
                    }
                } else if (target === "rna") {
                    renderActiveRnaSubtab();
                }
            });
        });
    }

    let _confirmResolver = null;

    function openModal(id) {
        $(id).classList.add("open");
    }

    function resolveConfirmModal(result) {
        const modal = $("modal-confirm");
        if (modal) modal.classList.remove("open");
        const resolver = _confirmResolver;
        _confirmResolver = null;
        if (typeof resolver === "function") {
            resolver(Boolean(result));
        }
    }

    function showConfirmModal(title, message, opts) {
        if (_confirmResolver) {
            resolveConfirmModal(false);
        }
        const o = opts || {};
        $("confirm-modal-title").textContent = title || "確認";
        $("confirm-modal-message").textContent = message || "";
        const okBtn = $("confirm-modal-ok");
        const cancelBtn = $("confirm-modal-cancel");
        okBtn.textContent = o.okText || "OK";
        cancelBtn.textContent = o.cancelText || "キャンセル";
        okBtn.className = o.danger ? "btn btn-danger" : "btn btn-primary";
        $("modal-confirm").classList.add("open");
        return new Promise((resolve) => {
            _confirmResolver = resolve;
        });
    }

    function closeAllModals() {
        resolveConfirmModal(false);
        document.querySelectorAll(".modal-backdrop").forEach((m) => m.classList.remove("open"));
    }

    function bindModals() {
        document.querySelectorAll(".modal-close").forEach((btn) => {
            btn.addEventListener("click", closeAllModals);
        });
        document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
            if (backdrop.id === "modal-confirm") return;
            backdrop.addEventListener("click", (e) => {
                if (e.target === backdrop) closeAllModals();
            });
        });

        $("confirm-modal-ok").addEventListener("click", () => resolveConfirmModal(true));
        $("confirm-modal-cancel").addEventListener("click", () => resolveConfirmModal(false));
        $("confirm-modal-close").addEventListener("click", () => resolveConfirmModal(false));
        $("modal-confirm").addEventListener("click", (e) => {
            if (e.target === $("modal-confirm")) resolveConfirmModal(false);
        });

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") {
                const confirmModal = $("modal-confirm");
                if (confirmModal && confirmModal.classList.contains("open")) {
                    resolveConfirmModal(false);
                    return;
                }
                closeAllModals();
                hideContextMenu();
            }
        });
        $("err-modal-copy").addEventListener("click", async () => {
            const txt = $("err-modal-text").value;
            if (!txt.trim()) return;
            await copyToClipboard(txt);
            flashCopyButton($("err-modal-copy"));
        });

        // 外部ツール設定モーダル
        $("btn-open-ext-settings").addEventListener("click", openExtToolsModal);
        $("hdr-rnastructure-badge").addEventListener("click", openExtToolsModal);
        // 更新確認モーダル
        $("btn-check-update").addEventListener("click", openUpdateModal);
        $("upd-btn-recheck").addEventListener("click", () => checkUpdates(false));
        $("upd-btn-open-page").addEventListener("click", async () => {
            const url = (state.update.info && state.update.info.release_url) ||
                "https://github.com/az0626/NucleoStudio/releases";
            await api().open_external_url(url);
        });
        $("upd-notes").addEventListener("click", async (e) => {
            const link = e.target && e.target.closest ? e.target.closest("a.md-ext-link") : null;
            if (!link) return;
            e.preventDefault();
            const url = link.getAttribute("data-external-url") || "";
            if (url && api()) {
                await api().open_external_url(url);
            }
        });
        $("upd-btn-cancel").addEventListener("click", async () => {
            if (!state.update.downloading || !state.update.jobId) return;
            $("upd-btn-cancel").disabled = true;
            await api().cancel_job(state.update.jobId);
        });
        $("upd-btn-install").addEventListener("click", startUpdateInstall);
        $("ext-btn-browse").addEventListener("click", async () => {
            const res = await api().browse_rnastructure_dir();
            if (res.ok && res.path) {
                $("ext-dir-input").value = res.path;
                await previewExtTools();
            }
        });
        $("ext-btn-auto").addEventListener("click", async () => {
            $("ext-dir-input").value = "";
            await previewExtTools();
        });
        $("ext-btn-recheck").addEventListener("click", previewExtTools);
        $("ext-btn-save").addEventListener("click", async () => {
            const res = await api().update_rnastructure_dir($("ext-dir-input").value);
            if (state.appInfo) {
                state.appInfo.config = res.config;
                state.appInfo.rnastructure = res.rnastructure;
            }
            updateHeaderRnaStatus(res.rnastructure);
            renderExtToolsStatus(res.rnastructure);
            const st = res.rnastructure;
            if (!st.available) {
                showErrorModal(
                    "外部ツール設定",
                    "設定を保存しましたが、RNAstructure がまだ検出できません。\nフォルダ位置をご確認ください。" +
                        (st.fallback_warning ? "\n\n" + st.fallback_warning : "")
                );
            } else if (st.fallback_warning) {
                showErrorModal(
                    "指定フォルダを確認してください",
                    st.fallback_warning +
                        "\n\n実際に使用中のフォルダ:\n" +
                        (st.exe_dir || "(未検出)")
                );
            } else {
                closeAllModals();
                const srcLabel = st.using_configured_dir ? "指定" : "自動検出";
                const verLabel = st.version ? " v" + st.version : "";
                showToast("RNAstructure 設定を適用しました (" + srcLabel + verLabel + ")");
            }
        });
    }

    async function openExtToolsModal() {
        const info = await api().get_app_info();
        $("ext-dir-input").value = info.config.rnastructure_exe_dir || "";
        renderExtToolsStatus(info.rnastructure);
        openModal("modal-ext-tools");
    }

    // ========================================================================
    // アプリ全体 右クリックメニュー & スプリッターリサイズ制御
    // ========================================================================
    function hideContextMenu() {
        const menu = $("app-context-menu");
        if (menu) {
            menu.style.display = "none";
            menu.innerHTML = "";
        }
    }

    function insertTextAtRange(el, start, end, insertion) {
        const val = el.value || "";
        const s = Math.max(0, Math.min(val.length, start));
        const e = Math.max(s, Math.min(val.length, end));
        el.value = val.slice(0, s) + insertion + val.slice(e);
        const caret = s + insertion.length;
        el.focus();
        if (typeof el.setSelectionRange === "function") {
            el.setSelectionRange(caret, caret);
        }
        el.dispatchEvent(new Event("input", { bubbles: true }));
    }

    function bindContextMenu() {
        const menu = $("app-context-menu");
        if (!menu) return;

        document.addEventListener("click", (e) => {
            if (!menu.contains(e.target)) hideContextMenu();
        });
        window.addEventListener("blur", hideContextMenu);
        window.addEventListener("resize", hideContextMenu);

        document.addEventListener("contextmenu", (e) => {
            e.preventDefault();
            hideContextMenu();

            const target = e.target;
            const field = target.closest(
                'textarea, input:not([type="checkbox"]):not([type="radio"]):not([type="button"])'
            );
            const selectableBox = target.closest(
                ".result-box, .pcr-log, .mono-box, .sequence-view-box"
            );

            const items = [];
            if (field) {
                const s = typeof field.selectionStart === "number" ? field.selectionStart : 0;
                const en = typeof field.selectionEnd === "number" ? field.selectionEnd : 0;
                const selText = (field.value || "").slice(s, en);
                const editable = !field.readOnly && !field.disabled;

                if (editable) {
                    items.push({
                        label: "切り取り",
                        disabled: !selText,
                        action: async () => {
                            await copyToClipboard(selText);
                            insertTextAtRange(field, s, en, "");
                        },
                    });
                    items.push({
                        label: "コピー",
                        disabled: !selText,
                        action: async () => {
                            await copyToClipboard(selText);
                        },
                    });
                    items.push({
                        label: "クリップボードから貼り付け",
                        action: async () => {
                            const clip = await readFromClipboard();
                            if (clip) {
                                insertTextAtRange(field, s, en, clip);
                            }
                        },
                    });
                    items.push({ sep: true });
                    items.push({
                        label: "すべて選択",
                        disabled: !(field.value || ""),
                        action: () => {
                            field.focus();
                            if (typeof field.select === "function") field.select();
                        },
                    });
                } else {
                    items.push({
                        label: "選択テキストをコピー",
                        disabled: !selText,
                        action: async () => {
                            await copyToClipboard(selText);
                        },
                    });
                    items.push({
                        label: "すべて選択",
                        disabled: !(field.value || ""),
                        action: () => {
                            field.focus();
                            if (typeof field.select === "function") field.select();
                        },
                    });
                }
            } else {
                const winSel = window.getSelection ? window.getSelection().toString() : "";
                items.push({
                    label: "選択テキストをコピー",
                    disabled: !winSel,
                    action: async () => {
                        await copyToClipboard(winSel);
                    },
                });
                if (selectableBox) {
                    items.push({ sep: true });
                    items.push({
                        label: "この領域をすべて選択",
                        action: () => {
                            if (!window.getSelection) return;
                            const range = document.createRange();
                            range.selectNodeContents(selectableBox);
                            const sel = window.getSelection();
                            sel.removeAllRanges();
                            sel.addRange(range);
                        },
                    });
                }
            }

            if (items.length === 0) return;

            items.forEach((it) => {
                if (it.sep) {
                    const sep = document.createElement("div");
                    sep.className = "ctx-sep";
                    menu.appendChild(sep);
                    return;
                }
                const btn = document.createElement("button");
                btn.type = "button";
                btn.className = "ctx-item" + (it.disabled ? " disabled" : "");
                btn.textContent = it.label;
                if (!it.disabled) {
                    btn.addEventListener("click", async () => {
                        hideContextMenu();
                        await it.action();
                    });
                }
                menu.appendChild(btn);
            });

            menu.style.display = "block";
            const mw = menu.offsetWidth || 200;
            const mh = menu.offsetHeight || 120;
            const left = Math.min(e.clientX, Math.max(8, window.innerWidth - mw - 8));
            const top = Math.min(e.clientY, Math.max(8, window.innerHeight - mh - 8));
            menu.style.left = left + "px";
            menu.style.top = top + "px";
        });
    }

    function notifyActiveTabResize() {
        if ($("pv-sub-struct").classList.contains("active")) {
            window.NucleoFornac.resize($("pv-fornac-container"));
        }
        if ($("pv-sub-map").classList.contains("active") && state.primer.lastResult) {
            renderPrimerMapViews(state.primer.lastResult.vis_data);
        }
        if ($("rna-sub-2d").classList.contains("active")) {
            window.NucleoFornac.resize($("rna-fornac-container"));
        }
        if ($("rna-sub-access").classList.contains("active")) {
            drawAccessibilityGraph();
        }
        if ($("rna-sub-dotplot").classList.contains("active")) {
            drawDotPlot();
        }
    }

    function setupVerticalSplitter(splitterId, leftId, minLeft = 280, minRight = 300) {
        const splitter = $(splitterId);
        const leftPane = $(leftId);
        if (!splitter || !leftPane) return;
        const parent = splitter.parentElement;

        splitter.addEventListener("mousedown", (e) => {
            if (e.button !== 0) return;
            e.preventDefault();
            const startX = e.clientX;
            const startW = leftPane.getBoundingClientRect().width;
            const totalW = parent.getBoundingClientRect().width;
            splitter.classList.add("dragging");
            document.body.classList.add("resizing-v");

            const onMove = (ev) => {
                const maxLeft = Math.max(minLeft, totalW - minRight - 14);
                const nextW = Math.max(minLeft, Math.min(maxLeft, startW + (ev.clientX - startX)));
                leftPane.style.flex = "0 0 " + nextW + "px";
                leftPane.style.width = nextW + "px";
                notifyActiveTabResize();
            };
            const onUp = () => {
                splitter.classList.remove("dragging");
                document.body.classList.remove("resizing-v");
                window.removeEventListener("mousemove", onMove);
                window.removeEventListener("mouseup", onUp);
                notifyActiveTabResize();
            };
            window.addEventListener("mousemove", onMove);
            window.addEventListener("mouseup", onUp);
        });
    }

    function setupHorizontalSplitter(splitterId, topId, bottomId, minTop = 70, minBottom = 70) {
        const splitter = $(splitterId);
        const topEl = $(topId);
        const bottomEl = bottomId ? $(bottomId) : null;
        if (!splitter || !topEl) return;
        const parent = splitter.parentElement;

        splitter.addEventListener("mousedown", (e) => {
            if (e.button !== 0) return;
            e.preventDefault();
            const startY = e.clientY;
            const startTopH = topEl.getBoundingClientRect().height;
            const startBottomH = bottomEl ? bottomEl.getBoundingClientRect().height : 0;
            const parentH = parent.getBoundingClientRect().height;
            splitter.classList.add("dragging");
            document.body.classList.add("resizing-h");

            const onMove = (ev) => {
                const dy = ev.clientY - startY;
                if (bottomEl) {
                    const combined = startTopH + startBottomH;
                    const nextTop = Math.max(minTop, Math.min(combined - minBottom, startTopH + dy));
                    const nextBottom = combined - nextTop;
                    topEl.style.flex = nextTop + " 1 0";
                    bottomEl.style.flex = nextBottom + " 1 0";
                } else {
                    const maxTop = Math.max(minTop, parentH - minBottom - 120);
                    const nextTop = Math.max(minTop, Math.min(maxTop, startTopH + dy));
                    topEl.style.height = nextTop + "px";
                    notifyActiveTabResize();
                }
            };
            const onUp = () => {
                splitter.classList.remove("dragging");
                document.body.classList.remove("resizing-h");
                window.removeEventListener("mousemove", onMove);
                window.removeEventListener("mouseup", onUp);
                notifyActiveTabResize();
            };
            window.addEventListener("mousemove", onMove);
            window.addEventListener("mouseup", onUp);
        });
    }

    function bindSplitters() {
        setupVerticalSplitter("pv-main-splitter", "pv-pane-left", 280, 300);
        setupVerticalSplitter("rna-main-splitter", "rna-pane-left", 280, 300);
        setupHorizontalSplitter("pv-res-splitter", "pv-fwd-pane", "pv-rev-pane", 70, 70);
        setupHorizontalSplitter("pv-thermo-splitter", "pv-thermo-wrap", null, 70, 140);
    }

    async function openUpdateModal() {
        openModal("modal-update");
        if (!state.update.downloading) {
            await checkUpdates(false);
        }
    }

    async function checkUpdates(silent) {
        if (!silent) {
            $("upd-status-badge").className = "badge badge-info";
            $("upd-status-badge").textContent = "確認中...";
            $("upd-notes").textContent = "GitHub Releases を確認しています...";
            $("upd-btn-recheck").disabled = true;
        }
        try {
            const res = await api().check_for_updates();
            state.update.info = res;
            updateHeaderUpdateButton(res);
            if (!silent) {
                renderUpdateModal(res);
            }
        } catch (_e) {
            // silent 時（オフラインなど）は通知しない
        } finally {
            if (!silent) {
                $("upd-btn-recheck").disabled = false;
            }
        }
    }

    function updateHeaderUpdateButton(info) {
        const btn = $("btn-check-update");
        if (!btn) return;
        if (info && info.ok && info.update_available) {
            btn.textContent = "⬆ 更新あり (v" + info.latest_version + ")";
            btn.classList.add("btn-header-update");
        } else {
            btn.textContent = "更新確認";
            btn.classList.remove("btn-header-update");
        }
    }

    function renderUpdateModal(info) {
        const badge = $("upd-status-badge");
        const verLine = $("upd-version-line");
        const notes = $("upd-notes");
        const installBtn = $("upd-btn-install");

        if (!info || !info.ok) {
            badge.className = "badge badge-warn";
            badge.textContent = "確認失敗";
            verLine.textContent = "現在: v" + ((info && info.current_version) || "-");
            notes.textContent = (info && info.error) || "更新情報を取得できませんでした。";
            installBtn.disabled = true;
            return;
        }

        verLine.textContent = "現在: v" + info.current_version + " / 最新: v" + info.latest_version;
        if (info.update_available) {
            badge.className = "badge badge-ok";
            badge.textContent = "新バージョン利用可能";
            if (info.installer_url) {
                const mb = info.installer_size_bytes > 0
                    ? " (" + (info.installer_size_bytes / (1024 * 1024)).toFixed(1) + " MB)"
                    : "";
                installBtn.textContent = "ダウンロードして更新" + mb;
                installBtn.disabled = false;
            } else {
                installBtn.textContent = "自動更新対象 (.exe) なし";
                installBtn.disabled = true;
            }
        } else {
            badge.className = "badge badge-muted";
            badge.textContent = "最新バージョンです";
            installBtn.textContent = "ダウンロードして更新";
            installBtn.disabled = true;
        }
        notes.innerHTML = renderSafeMarkdown(info.release_notes || "");
    }

    async function startUpdateInstall() {
        const info = state.update.info;
        if (!info || !info.ok || !info.installer_url || state.update.downloading) return;
        const accepted = await showConfirmModal(
            "アップデートの確認",
            "新しいバージョン (v" + info.latest_version + ") をダウンロードしてインストーラーを起動します。\n" +
                "※ 実行中のアプリを上書きするため、インストール開始時に自動で閉じます。続行しますか？",
            { okText: "更新を実行" }
        );
        if (!accepted) {
            return;
        }

        const startRes = await api().start_update_download(
            info.installer_url,
            info.installer_name || ("NucleoStudio-Setup-" + info.latest_version + ".exe"),
            true
        );
        if (!startRes.ok) {
            showErrorModal("更新エラー", startRes.error || "ダウンロードを開始できませんでした。");
            return;
        }

        state.update.downloading = true;
        state.update.jobId = startRes.job_id;
        $("upd-btn-install").disabled = true;
        $("upd-btn-recheck").disabled = true;
        $("upd-btn-cancel").style.display = "inline-flex";
        $("upd-btn-cancel").disabled = false;
        $("upd-progress-row").style.display = "flex";
        $("upd-spinner").classList.add("active");
        $("upd-progress-text").textContent = "ダウンロードを開始しています...";
        $("upd-progress-text").style.color = "#0284c7";

        const poll = async () => {
            const job = await api().poll_job(startRes.job_id);
            if (job.status === "running" || job.status === "cancelling") {
                $("upd-progress-text").textContent = job.progress || "ダウンロード中...";
                setTimeout(poll, 100);
                return;
            }
            state.update.downloading = false;
            state.update.jobId = null;
            $("upd-spinner").classList.remove("active");
            $("upd-btn-cancel").style.display = "none";
            $("upd-btn-recheck").disabled = false;

            if (job.status === "cancelled") {
                $("upd-progress-text").textContent = "⏹ ダウンロードをキャンセルしました";
                $("upd-progress-text").style.color = "#d97706";
                renderUpdateModal(state.update.info);
                return;
            }
            if (job.status === "error") {
                $("upd-progress-text").textContent = "✖ ダウンロードに失敗しました";
                $("upd-progress-text").style.color = "#dc2626";
                renderUpdateModal(state.update.info);
                showErrorModal("アップデートエラー", job.error);
                return;
            }

            const res = job.result || {};
            $("upd-progress-text").textContent = res.will_close
                ? "✔ インストーラーを起動しました。アプリを終了して更新を実行します..."
                : "✔ インストーラーを起動しました: " + (res.installer_path || "");
            $("upd-progress-text").style.color = "#16a34a";
        };
        setTimeout(poll, 80);
    }

    async function previewExtTools() {
        const res = await api().check_rnastructure_preview($("ext-dir-input").value);
        renderExtToolsStatus(res.rnastructure);
    }

    function renderExtToolsStatus(st) {
        const badge = $("ext-status-badge");
        const verStr = st.version ? "v" + st.version : "(不明)";
        if (st.available && !st.fallback_warning) {
            badge.className = "badge badge-ok";
            badge.textContent =
                "状態: 利用可能 (" +
                (st.using_configured_dir ? "指定フォルダを適用中" : "自動検出") +
                (st.version ? " / v" + st.version : "") +
                ")";
        } else if (st.available && st.fallback_warning) {
            badge.className = "badge badge-warn";
            badge.textContent =
                "注意: 指定フォルダ未検出（自動検出へフォールバック中" +
                (st.version ? " / v" + st.version : "") +
                "）";
        } else {
            badge.className = "badge badge-warn";
            badge.textContent = "状態: 未検出 / 一部不足";
        }

        const applyLine = st.fallback_warning
            ? "⚠ フォールバック警告: " + st.fallback_warning
            : st.available
                ? st.using_configured_dir
                    ? "ユーザー指定フォルダを使用中"
                    : "自動検出を使用中"
                : "未検出";

        const coreLine = st.core_tools
            .map((t) => t + "(" + (st.found_tools.includes(t) ? "OK" : "NG") + ")")
            .join(", ");
        const optLine = st.optional_tools
            .map((t) => t + "(" + (st.found_tools.includes(t) ? "OK" : "なし") + ")")
            .join(", ");
        $("ext-detail-box").textContent = [
            "適用状態: " + applyLine,
            "検出バージョン: " + verStr,
            "指定フォルダ: " + (st.configured_dir || "(未指定・自動検出)"),
            "使用中 exe フォルダ: " + (st.exe_dir || "(未検出)"),
            "使用中 data_tables: " + (st.data_tables_dir || "(未検出)"),
            "メッセージ: " + st.message,
            "",
            "必須ツール: " + coreLine,
            "拡張ツール: " + optLine,
            "",
            "入手先: Mathews Lab RNAstructure (https://rna.urmc.rochester.edu/RNAstructure.html)",
            "※ 親フォルダ・exe フォルダ、または展開直下のサブフォルダ構成を指定できます。",
        ].join("\n");
    }

    // ========================================================================
    // タブ 1: プライマー検証 (HTML レポート統合 + fornac)
    // ========================================================================
    function bindPrimerTab() {
        document.querySelectorAll("[data-pv-subtab]").forEach((btn) => {
            btn.addEventListener("click", () => {
                const sub = btn.getAttribute("data-pv-subtab");
                document.querySelectorAll("[data-pv-subtab]").forEach((b) => b.classList.remove("active"));
                document.querySelectorAll("#tab-primer .subtab-panel").forEach((p) => p.classList.remove("active"));
                btn.classList.add("active");
                $("pv-sub-" + sub).classList.add("active");

                if (sub === "struct") {
                    renderSelectedPrimerStructure();
                } else if (sub === "map" && state.primer.lastResult) {
                    renderPrimerMapViews(state.primer.lastResult.vis_data);
                }
            });
        });

        const markDirty = () => {
            if (state.primer.running || !state.primer.lastResult) return;
            const st = $("pv-status-text");
            st.textContent = "● 入力が変更されました（未チェック）";
            st.style.color = "#d97706";
            $("pv-result-heading").textContent = "検証結果 (入力変更あり・未チェック)";
        };

        ["pv-template", "pv-fwd", "pv-rev"].forEach((id) => {
            $(id).addEventListener("input", markDirty);
        });
        $("pv-is-final").addEventListener("change", markDirty);
        ["pv-fwd", "pv-rev"].forEach((id) => {
            $(id).addEventListener("keydown", (e) => {
                if (e.key === "Enter") {
                    e.preventDefault();
                    runPrimerCheck();
                }
            });
        });

        $("pv-btn-run").addEventListener("click", runPrimerCheck);
        $("pv-btn-cancel").addEventListener("click", async () => {
            if (!state.primer.running || !state.primer.jobId) return;
            $("pv-btn-cancel").disabled = true;
            $("pv-btn-cancel").textContent = "中断中...";
            await api().cancel_job(state.primer.jobId);
        });
        $("pv-btn-clear").addEventListener("click", async () => {
            if (state.primer.running) return;
            if (!(await showConfirmModal("入力クリアの確認", "プライマー検証の入力内容と結果をすべて消去しますか？", { okText: "消去する", danger: true }))) return;
            $("pv-template").value = "";
            $("pv-fwd").value = "";
            $("pv-rev").value = "";
            $("pv-is-final").checked = false;
            state.primer.lastResult = null;
            state.primer.selectedStructIndex = -1;
            $("pv-result-fwd").innerHTML = "";
            $("pv-result-rev").innerHTML = "";
            $("pv-thermo-tbody").innerHTML =
                '<tr><td colspan="4" style="text-align:center; color:#64748b;">チェックを実行すると表示されます。</td></tr>';
            $("pv-struct-selected-label").textContent = "-";
            $("pv-struct-text").textContent = "-";
            window.NucleoFornac.clear($("pv-fornac-container"));
            $("pv-fornac-container").innerHTML =
                '<div class="empty-placeholder">チェックを実行すると、ここに Primer3 / RNAstructure の構造が fornac で表示されます。</div>';
            window.NucleoPrimerMap.renderAll(null, $("pv-map-canvas"), $("pv-template-seq-view"), $("pv-amplicon-seq-view"));
            $("pv-result-heading").textContent = "検証結果";
            $("pv-status-text").textContent = "待機中（配列を入力して「チェック実行」を押してください）";
            $("pv-status-text").style.color = "#475569";
        });

        $("pv-btn-params").addEventListener("click", () => {
            const p = state.primer.params;
            $("mp-dna-conc").value = p.dna_conc;
            $("mp-mv-conc").value = p.mv_conc;
            $("mp-dv-conc").value = p.dv_conc;
            $("mp-dntp-conc").value = p.dntp_conc;
            $("mp-engine").value = p.structure_engine_mode;
            $("mp-temp").value = p.structure_temp_c;
            openModal("modal-primer-params");
        });

        $("mp-btn-save").addEventListener("click", async () => {
            const vals = {
                dna_conc: parseFloat($("mp-dna-conc").value),
                mv_conc: parseFloat($("mp-mv-conc").value),
                dv_conc: parseFloat($("mp-dv-conc").value),
                dntp_conc: parseFloat($("mp-dntp-conc").value),
                structure_engine_mode: $("mp-engine").value,
                structure_temp_c: parseFloat($("mp-temp").value),
            };
            if (Object.values(vals).some((v) => typeof v === "number" && Number.isNaN(v))) {
                showErrorModal("入力エラー", "パラメータには数値を入力してください。");
                return;
            }
            Object.assign(state.primer.params, vals);
            await api().save_primer_settings(vals.structure_engine_mode, vals.structure_temp_c);
            markDirty();
            closeAllModals();
        });

        $("pv-color-mode").addEventListener("change", () => {
            renderSelectedPrimerStructure();
        });
        $("pv-btn-fornac-reset").addEventListener("click", () => {
            window.NucleoFornac.resetView($("pv-fornac-container"));
        });
        $("pv-btn-fornac-svg").addEventListener("click", async () => {
            const svg = window.NucleoFornac.exportSvg($("pv-fornac-container"));
            if (!svg) return;
            await api().save_text_file("primer_structure.svg", svg, "SVG ファイル", "*.svg");
        });
    }

    async function runPrimerCheck() {
        if (state.primer.running) return;
        const p = state.primer.params;
        const payload = {
            template: $("pv-template").value,
            fwd_primer: $("pv-fwd").value,
            rev_primer: $("pv-rev").value,
            is_final_pcr: $("pv-is-final").checked,
            ...p,
        };

        const startRes = await api().start_primer_check(payload);
        if (!startRes.ok) {
            showErrorModal("入力エラー", startRes.error || "入力を確認してください。");
            return;
        }

        $("pv-fwd").value = startRes.cleaned.fwd;
        $("pv-rev").value = startRes.cleaned.rev;
        $("pv-template").value = startRes.cleaned.template;

        state.primer.running = true;
        state.primer.jobId = startRes.job_id;
        $("pv-btn-run").disabled = true;
        $("pv-btn-run").textContent = "検証中...";
        $("pv-btn-cancel").style.display = "inline-flex";
        $("pv-btn-cancel").disabled = false;
        $("pv-btn-cancel").textContent = "キャンセル";
        $("pv-spinner").classList.add("active");
        $("pv-status-text").textContent = "検証中... 初期化しています";
        $("pv-status-text").style.color = "#0284c7";
        $("pv-result-heading").textContent = "検証結果 (実行中...)";
        $("pv-result-fwd").innerHTML = '<div style="color:#64748b; font-style:italic;">検証を実行しています...</div>';
        $("pv-result-rev").innerHTML = '<div style="color:#64748b; font-style:italic;">検証を実行しています...</div>';

        const poll = async () => {
            const job = await api().poll_job(startRes.job_id);
            if (job.status === "running" || job.status === "cancelling") {
                const sec = typeof job.elapsed_sec === "number" ? " (" + job.elapsed_sec.toFixed(1) + "秒)" : "";
                $("pv-status-text").textContent = "検証中... " + (job.progress || "") + sec;
                setTimeout(poll, 60);
                return;
            }
            state.primer.running = false;
            state.primer.jobId = null;
            $("pv-spinner").classList.remove("active");
            $("pv-btn-run").disabled = false;
            $("pv-btn-run").textContent = "チェック実行";
            $("pv-btn-cancel").style.display = "none";

            if (job.status === "cancelled") {
                $("pv-status-text").textContent = "⏹ 検証をキャンセルしました";
                $("pv-status-text").style.color = "#d97706";
                $("pv-result-heading").textContent = "検証結果 (キャンセル)";
                return;
            }

            if (job.status === "error") {
                $("pv-status-text").textContent = "✖ エラーにより検証が中断されました";
                $("pv-status-text").style.color = "#dc2626";
                $("pv-result-heading").textContent = "検証結果 (エラー)";
                showErrorModal("プライマー検証エラー", job.error);
                return;
            }

            const res = job.result;
            state.primer.lastResult = res;
            renderPrimerValidationList($("pv-result-fwd"), res.fwd_results);
            renderPrimerValidationList($("pv-result-rev"), res.rev_results);
            renderPrimerThermoTable(res.structures);
            renderPrimerMapViews(res.vis_data);

            $("pv-result-heading").textContent = "検証結果 (最終実行: " + res.timestamp + ")";
            if (res.ng_count === 0) {
                $("pv-status-text").textContent =
                    "✔ 完了 (" + res.timestamp + " / " + res.elapsed_sec.toFixed(2) + "秒) — 全項目 OK";
                $("pv-status-text").style.color = "#16a34a";
            } else {
                $("pv-status-text").textContent =
                    "⚠ 完了 (" + res.timestamp + " / " + res.elapsed_sec.toFixed(2) + "秒) — NG " + res.ng_count + "件";
                $("pv-status-text").style.color = "#dc2626";
            }
        };
        setTimeout(poll, 25);
    }

    function renderPrimerValidationList(container, items) {
        container.innerHTML = "";
        (items || []).forEach((r) => {
            const div = document.createElement("div");
            div.className = "res-item";
            const tagClass = r.is_valid ? "res-tag-ok" : "res-tag-ng";
            const mark = r.is_valid ? "[ OK ]" : "[ NG ]";
            let html =
                '<span class="' + tagClass + '">' + mark + "</span> " +
                "<strong>[" + escapeHtml(r.category) + "]</strong> " +
                escapeHtml(r.message);
            if (Array.isArray(r.detail) && r.detail.length > 0) {
                html += r.detail.map((d) => '<div class="res-detail">・' + escapeHtml(d) + "</div>").join("");
            }
            div.innerHTML = html;
            container.appendChild(div);
        });
    }

    function renderPrimerThermoTable(structures) {
        const tbody = $("pv-thermo-tbody");
        tbody.innerHTML = "";
        if (!structures || structures.length === 0) {
            tbody.innerHTML = '<tr><td colspan="4" style="text-align:center; color:#64748b;">二次構造データはありません。</td></tr>';
            state.primer.selectedStructIndex = -1;
            renderSelectedPrimerStructure();
            return;
        }

        let defaultIdx = structures.findIndex((s) => !s.is_valid);
        if (defaultIdx === -1) {
            defaultIdx = structures.findIndex((s) => s.pairs_count > 0);
        }
        if (defaultIdx === -1) defaultIdx = 0;

        structures.forEach((s, idx) => {
            const tr = document.createElement("tr");
            tr.className = "clickable" + (idx === defaultIdx ? " selected" : "");
            const badge = s.is_valid
                ? '<span class="badge badge-ok">OK</span>'
                : '<span class="badge badge-err">NG</span>';
            const target = s.category_name === "Hetero-Dimer" ? "Fwd / Rev" : (s.primer || "-");
            tr.innerHTML =
                "<td><strong>" + escapeHtml(s.category_name) + "</strong></td>" +
                "<td>" + escapeHtml(target) + "</td>" +
                "<td>" + badge + "</td>" +
                "<td>" + escapeHtml(s.message) + "</td>";
            tr.addEventListener("click", () => {
                tbody.querySelectorAll("tr").forEach((row) => row.classList.remove("selected"));
                tr.classList.add("selected");
                state.primer.selectedStructIndex = idx;
                renderSelectedPrimerStructure();
            });
            tbody.appendChild(tr);
        });

        state.primer.selectedStructIndex = defaultIdx;
        renderSelectedPrimerStructure();
    }

    function renderSelectedPrimerStructure() {
        const res = state.primer.lastResult;
        const idx = state.primer.selectedStructIndex;
        if (!res || !res.structures || idx < 0 || idx >= res.structures.length) {
            return;
        }
        const st = res.structures[idx];
        const label =
            (st.primer || "-") + " / " + st.category_name + " (" + st.engine + ")";
        $("pv-struct-selected-label").textContent = label;

        const detailsText = [
            "評価: " + st.message,
            "エンジン: " + st.engine,
            st.dot_bracket ? "\nDot-Bracket:\n" + st.dot_bracket : "",
            st.structure ? "\n構造テキスト:\n" + st.structure : "",
        ]
            .filter(Boolean)
            .join("\n");
        $("pv-struct-text").textContent = detailsText || "-";

        window.NucleoFornac.render($("pv-fornac-container"), {
            seq1: st.seq1,
            seq2: st.seq2,
            dotBracket: st.dot_bracket,
            strandBreak: st.strand_break,
            colorMode: $("pv-color-mode").value,
            name: st.category_name,
            applyForce: true,
        });
    }

    function renderPrimerMapViews(visData) {
        window.NucleoPrimerMap.renderAll(
            visData,
            $("pv-map-canvas"),
            $("pv-template-seq-view"),
            $("pv-amplicon-seq-view")
        );
    }

    // ========================================================================
    // タブ 2: 配列ユーティリティ
    // ========================================================================
    function bindSeqUtilTab() {
        document.querySelectorAll("[data-su-action]").forEach((btn) => {
            btn.addEventListener("click", async () => {
                const action = btn.getAttribute("data-su-action");
                const raw = $("su-input").value;
                const usePromoter = $("su-use-promoter").checked;
                const res = await api().run_sequence_utility(action, raw, usePromoter);
                const infoEl = $("su-info");
                if (!res.ok) {
                    $("su-output").value = res.error || "エラーが発生しました。";
                    $("su-output").style.color = "#dc2626";
                    $("su-stats").textContent = res.length_label || "エラー";
                    infoEl.style.display = "none";
                    infoEl.textContent = "";
                } else {
                    $("su-output").value = res.output;
                    $("su-output").style.color = "#1e293b";
                    $("su-stats").textContent = res.length_label;
                    if (res.info_note) {
                        infoEl.textContent = res.info_note;
                        infoEl.className = "badge " + (res.promoter_name ? "badge-ok" : "badge-info");
                        infoEl.style.display = "inline-flex";
                    } else {
                        infoEl.style.display = "none";
                        infoEl.textContent = "";
                    }
                }
                if (res.non_standard && res.non_standard.length > 0) {
                    const chars = res.non_standard.join(", ");
                    $("su-warn").textContent = "⚠ 標準外文字が検出されました: " + chars;
                } else {
                    $("su-warn").textContent = "";
                }
            });
        });

        $("su-btn-clear").addEventListener("click", () => {
            $("su-input").value = "";
            $("su-output").value = "";
            $("su-stats").textContent = "長さ: 0 bp";
            $("su-info").style.display = "none";
            $("su-info").textContent = "";
            $("su-warn").textContent = "";
        });

        $("su-btn-copy").addEventListener("click", async () => {
            const txt = $("su-output").value;
            if (!txt.trim()) return;
            await copyToClipboard(txt);
            flashCopyButton($("su-btn-copy"));
        });
    }

    // ========================================================================
    // タブ 3: PCRシミュレーション
    // ========================================================================
    function bindPcrSimTab() {
        addPcrStageRow();

        $("ps-btn-add-stage").addEventListener("click", () => addPcrStageRow());
        $("ps-btn-remove-stage").addEventListener("click", () => {
            const list = $("ps-stage-list");
            if (list.children.length > 1) {
                list.removeChild(list.lastElementChild);
            }
        });
        $("ps-btn-clear").addEventListener("click", async () => {
            if (!(await showConfirmModal("入力クリアの確認", "多段階PCRの入力内容をすべて消去しますか？", { okText: "消去する", danger: true }))) return;
            $("ps-template").value = "";
            $("ps-target").value = "";
            const list = $("ps-stage-list");
            list.innerHTML = "";
            addPcrStageRow();
            state.pcrSim.lastLogText = "";
            state.pcrSim.lastFinalProduct = "";
            $("ps-btn-copy-product").disabled = true;
            $("ps-btn-copy-log").disabled = true;
            $("ps-btn-save-log").disabled = true;
            $("ps-output").textContent = "ステージを入力して「シミュレーション実行」を押してください。";
        });
        $("ps-btn-copy-product").addEventListener("click", async () => {
            if (!state.pcrSim.lastFinalProduct) return;
            await copyToClipboard(state.pcrSim.lastFinalProduct);
            flashCopyButton($("ps-btn-copy-product"));
            showToast("最終PCR産物配列をコピーしました");
        });
        $("ps-btn-copy-log").addEventListener("click", async () => {
            if (!state.pcrSim.lastLogText) return;
            await copyToClipboard(state.pcrSim.lastLogText);
            flashCopyButton($("ps-btn-copy-log"));
            showToast("シミュレーション結果をコピーしました");
        });
        $("ps-btn-save-log").addEventListener("click", async () => {
            if (!state.pcrSim.lastLogText) return;
            const res = await api().save_text_file(
                "pcr_simulation_result.txt",
                state.pcrSim.lastLogText,
                "テキストファイル",
                "*.txt"
            );
            if (res && res.ok) {
                showToast("ファイルに保存しました: " + res.path);
            } else if (res && !res.cancelled && res.error) {
                showErrorModal("ファイル保存エラー", res.error);
            }
        });
        $("ps-btn-run").addEventListener("click", runPcrSimulation);

        $("ps-btn-open-designer").addEventListener("click", () => {
            openModal("modal-pcr-designer");
        });
        $("pd-btn-run").addEventListener("click", runPcrDesigner);
        $("pd-btn-apply").addEventListener("click", async () => {
            const stages = state.pcrSim.designedStages;
            if (!stages || stages.length === 0) return;
            if (!(await showConfirmModal("設計結果の反映", "現在のステージ設定をクリアして、設計されたプライマーを反映しますか？", { okText: "反映する" }))) return;
            const list = $("ps-stage-list");
            list.innerHTML = "";
            stages.forEach((st) => addPcrStageRow(st.fwd_primer, st.rev_primer));
            closeAllModals();
        });
    }

    function addPcrStageRow(fwdVal = "", revVal = "") {
        const list = $("ps-stage-list");
        const idx = list.children.length + 1;
        const row = document.createElement("div");
        row.className = "stage-row";
        row.innerHTML =
            '<strong style="font-size:12px;">Stage ' + idx + ':</strong>' +
            '<input type="text" class="mono ps-fwd" placeholder="Fwd Primer" value="' + escapeHtml(fwdVal) + '" />' +
            '<input type="text" class="mono ps-rev" placeholder="Rev Primer" value="' + escapeHtml(revVal) + '" />';
        list.appendChild(row);
    }

    async function runPcrSimulation() {
        const stages = Array.from($("ps-stage-list").querySelectorAll(".stage-row")).map((row) => ({
            fwd: row.querySelector(".ps-fwd").value,
            rev: row.querySelector(".ps-rev").value,
        }));
        const res = await api().run_pcr_simulation($("ps-template").value, $("ps-target").value, stages);
        if (!res.ok) {
            showErrorModal("PCR シミュレーション入力エラー", res.error);
            return;
        }

        const lines = ["--- PCR Simulation Start (Extension-Aware) ---\n"];
        res.stages.forEach((st) => {
            lines.push("Running PCR Stage " + st.stage + "...");
            if (st.success) {
                lines.push("  [ OK ] Fwd アニーリング位置: " + st.fwd_start + " (マッチ長: " + st.fwd_anneal_len + " bp)");
                lines.push("         Rev アニーリング位置: " + st.rev_start + " (マッチ長: " + st.rev_anneal_len + " bp)");
                lines.push("  Stage " + st.stage + " Product (Len: " + st.product.length + " bp):");
                lines.push("  Seq: " + st.product);
                lines.push("----------------------------------------\n");
            } else {
                lines.push("  [ NG ] " + st.error_message);
                lines.push("\n[Result] PCR Failed at Stage " + st.stage);
            }
        });
        if (!res.failed && res.final_product) {
            lines.push("\n--- Final Verification ---");
            if (res.target_match === true) {
                lines.push("✅ 成功: 最終PCR産物は目的の配列と完全に一致しました。");
            } else if (res.target_match === false) {
                lines.push("❌ 失敗: 最終PCR産物は目的の配列と一致しませんでした。");
                lines.push("  得られた配列長: " + res.final_length + " bp / 目的の配列長: " + res.target_length + " bp");
            } else {
                lines.push("✅ シミュレーション完了: すべてのステージが成功しました (最終産物長: " + res.final_length + " bp)");
            }
        }
        const outText = lines.join("\n");
        $("ps-output").textContent = outText;
        state.pcrSim.lastLogText = outText;
        state.pcrSim.lastFinalProduct = !res.failed && res.final_product ? res.final_product : "";
        $("ps-btn-copy-log").disabled = !outText;
        $("ps-btn-save-log").disabled = !outText;
        $("ps-btn-copy-product").disabled = !state.pcrSim.lastFinalProduct;
    }

    async function runPcrDesigner() {
        const res = await api().run_pcr_designer(
            $("ps-template").value,
            $("ps-target").value,
            $("pd-max-len").value,
            $("pd-target-tm").value
        );
        if (!res.success) {
            $("pd-output").textContent = "❌ 設計失敗:\n" + (res.error || "");
            $("pd-btn-apply").disabled = true;
            state.pcrSim.designedStages = null;
            return;
        }
        const lines = [
            "✅ 設計成功！ 推奨ステージ数: " + res.stages.length,
            "共通コアアニーリング領域長: " + res.core_len + " bp",
            "追加配列長: 左側 5'端 " + res.left_overhang_len + " bp | 右側 3'端 " + res.right_overhang_len + " bp\n",
        ];
        res.stages.forEach((st) => {
            lines.push("--- Stage " + st.stage + " (" + st.type + ") ---");
            lines.push("  Fwd (" + st.fwd_len + "mer, Tm=" + st.fwd_tm.toFixed(1) + "°C): " + st.fwd_primer);
            lines.push("  Rev (" + st.rev_len + "mer, Tm=" + st.rev_tm.toFixed(1) + "°C): " + st.rev_primer);
            lines.push("  説明: " + st.description + "\n");
        });
        $("pd-output").textContent = lines.join("\n");
        state.pcrSim.designedStages = res.stages;
        $("pd-btn-apply").disabled = false;
    }

    // ========================================================================
    // タブ 4: 核酸構造・複合体予測 (単鎖 / ホモ二量体 / ヘテロ複合体 + fornac)
    // ========================================================================
    const NA_SINGLE_OPTIONS = [
        { value: "rna", label: "RNA (標準 Turner)" },
        { value: "rna_invivo", label: "RNA (DMEM 生理条件・37°C)" },
        { value: "dna", label: "DNA (--DNA)" },
    ];

    const NA_HETERO_OPTIONS = [
        { value: "rna+rna", label: "RNA + RNA (標準 Turner)" },
        { value: "rna_invivo+rna_invivo", label: "RNA + RNA (DMEM 生理条件・37°C)" },
        { value: "dna+dna", label: "DNA + DNA (--DNA)" },
        { value: "rna+dna", label: "RNA (鎖1) + DNA (鎖2) ハイブリッド" },
        { value: "dna+rna", label: "DNA (鎖1) + RNA (鎖2) ハイブリッド" },
    ];

    const NA_DESC_MAP = {
        rna: "標準的な 1M Na+ 溶液の RNA 熱力学モデル（任意温度可・Turner 2004）",
        rna_invivo: "細胞内・DMEM 培養液様の生理的イオン条件を模倣したモデル（37.0°C 固定）",
        dna: "一本鎖 DNA・PCR プライマー向けパラメータ（Mathews 2004、任意温度可）",
        "rna+rna": "RNA 同士の 2 鎖複合体・標準 Turner パラメータで評価",
        "rna_invivo+rna_invivo": "RNA 同士の 2 鎖複合体・DMEM 生理条件モデル（37.0°C 固定）",
        "dna+dna": "DNA 同士の 2 鎖複合体・DNA 熱力学パラメータで評価",
        "rna+dna": "Sugimoto (1995) DNA-RNA ハイブリッドパラメータ + 各鎖分子内予測（任意温度可）",
        "dna+rna": "Sugimoto (1995) DNA-RNA ハイブリッドパラメータ + 各鎖分子内予測（任意温度可）",
    };

    const MODE_SINGLE_OPTIONS = [
        { value: "mfe", label: "MFE (Fold)" },
        { value: "probknot", label: "シュードノット (ProbKnot)" },
        { value: "shapeknots", label: "高精度シュードノット (ShapeKnots)" },
        { value: "mea", label: "MEA (MaxExpect)" },
        { value: "allsub", label: "準最適構造 (AllSub)" },
    ];

    const MODE_COMPLEX_OPTIONS = [
        { value: "mfe", label: "MFE (bifold)" },
        { value: "probknot", label: "シュードノット (ProbKnot / bipartition)" },
        { value: "mea", label: "MEA (MaxExpect / bipartition)" },
        { value: "allsub", label: "準最適構造 (bifold / AllSub)" },
    ];

    const MODE_DESC_MAP = {
        probknot: "分配関数（塩基対確率）から最尤対合を抽出し、シュードノットも予測・高速（ΔG 算出なし）",
        shapeknots: "エネルギーモデル上でシュードノットを直接探索・ΔG 算出可（RNA 単鎖・37.0°C・標準 RNA 固定）",
        mfe: "最小自由エネルギー (ΔG 最小) の最安定構造を予測・高速（シュードノット非対応）",
        mea: "期待精度最大 (MEA) の安定なコンセンサス構造を抽出（シュードノット非対応）",
        allsub: "MFE に近い準最適構造群を幅広く列挙して比較（シュードノット非対応）",
    };

    function isHybridSelected() {
        const val = $("rna-na-type").value;
        return state.rna.complexMode === "heterodimer" && (val === "rna+dna" || val === "dna+rna");
    }

    function updateRnaConditionHelps() {
        const naVal = $("rna-na-type").value;
        const modeVal = $("rna-mode").value;
        $("rna-na-desc").textContent = NA_DESC_MAP[naVal] || "";
        if (isHybridSelected()) {
            $("rna-mode-desc").textContent =
                "DNA-RNA ハイブリッド選択時は Sugimoto (1995) ハイブリッド DP + 各鎖 MFE 分子内予測で計算します。";
        } else {
            $("rna-mode-desc").textContent = MODE_DESC_MAP[modeVal] || "";
        }
    }

    function rebuildNaSelectOptions() {
        const sel = $("rna-na-type");
        const prev = sel.value;
        const options = state.rna.complexMode === "heterodimer" ? NA_HETERO_OPTIONS : NA_SINGLE_OPTIONS;
        sel.innerHTML = "";
        options.forEach((opt) => {
            const o = document.createElement("option");
            o.value = opt.value;
            o.textContent = opt.label;
            sel.appendChild(o);
        });
        if (options.some((o) => o.value === prev)) {
            sel.value = prev;
        } else if (state.rna.complexMode === "heterodimer" && (prev === "rna" || prev === "dna" || prev === "rna_invivo")) {
            sel.value = prev + "+" + prev;
        } else if (state.rna.complexMode !== "heterodimer" && prev.includes("+")) {
            const parts = prev.split("+");
            sel.value = parts[0] === parts[1] ? parts[0] : "rna";
        }
        updateRnaConditionHelps();
    }

    function rebuildModeSelectOptions() {
        const sel = $("rna-mode");
        const prev = sel.value || "mfe";
        const options = state.rna.complexMode === "single" ? MODE_SINGLE_OPTIONS : MODE_COMPLEX_OPTIONS;
        sel.innerHTML = "";
        options.forEach((opt) => {
            const o = document.createElement("option");
            o.value = opt.value;
            o.textContent = opt.label;
            sel.appendChild(o);
        });
        if (options.some((o) => o.value === prev)) {
            sel.value = prev;
        } else {
            sel.value = "mfe";
        }
        updateRnaConditionHelps();
    }

    function setComplexMode(mode) {
        if (!["single", "homodimer", "heterodimer"].includes(mode)) return;
        state.rna.complexMode = mode;
        document.querySelectorAll(".segment-btn[data-complex-mode]").forEach((btn) => {
            btn.classList.toggle("active", btn.getAttribute("data-complex-mode") === mode);
        });
        $("rna-seq2-block").style.display = mode === "heterodimer" ? "block" : "none";
        $("rna-seq1-label").textContent =
            mode === "heterodimer" ? "鎖 1 の塩基配列 (5' → 3')" : "塩基配列入力 (5' → 3')";
        rebuildNaSelectOptions();
        rebuildModeSelectOptions();
        updateRnaSeqLen();
    }

    function bindRnaTab() {
        document.querySelectorAll(".segment-btn[data-complex-mode]").forEach((btn) => {
            btn.addEventListener("click", () => {
                setComplexMode(btn.getAttribute("data-complex-mode"));
            });
        });

        document.querySelectorAll("[data-rna-subtab]").forEach((btn) => {
            btn.addEventListener("click", () => {
                const sub = btn.getAttribute("data-rna-subtab");
                document.querySelectorAll("[data-rna-subtab]").forEach((b) => b.classList.remove("active"));
                document.querySelectorAll("#tab-rna .subtab-panel").forEach((p) => p.classList.remove("active"));
                btn.classList.add("active");
                $("rna-sub-" + sub).classList.add("active");
                renderActiveRnaSubtab();
            });
        });

        const markRnaDirty = () => {
            updateRnaSeqLen();
            if (!state.rna.running && state.rna.lastResult) {
                $("rna-status-text").textContent = "● 入力が変更されました（未再解析）";
                $("rna-status-text").style.color = "#d97706";
            }
        };

        $("rna-seq").addEventListener("input", markRnaDirty);
        $("rna-seq2").addEventListener("input", markRnaDirty);
        $("rna-na-type").addEventListener("change", updateRnaConditionHelps);
        $("rna-mode").addEventListener("change", updateRnaConditionHelps);

        const bindSeqHelpers = (textareaId, cleanBtnId, toRnaBtnId, toDnaBtnId, clearBtnId) => {
            $(cleanBtnId).addEventListener("click", async () => {
                const res = await api().clean_rna_sequence($(textareaId).value, false, false);
                $(textareaId).value = res.sequence;
                markRnaDirty();
                if (res.non_standard && res.non_standard.length > 0) {
                    showErrorModal(
                        "非標準塩基文字の検出",
                        "標準塩基 (A, T, G, C, U) 以外の文字が含まれています:\n" + res.non_standard.join(", ")
                    );
                }
            });
            $(toRnaBtnId).addEventListener("click", async () => {
                const res = await api().clean_rna_sequence($(textareaId).value, true, false);
                $(textareaId).value = res.sequence;
                markRnaDirty();
            });
            $(toDnaBtnId).addEventListener("click", async () => {
                const res = await api().clean_rna_sequence($(textareaId).value, false, true);
                $(textareaId).value = res.sequence;
                markRnaDirty();
            });
            $(clearBtnId).addEventListener("click", () => {
                $(textareaId).value = "";
                markRnaDirty();
            });
        };
        bindSeqHelpers("rna-seq", "rna-btn-clean", "rna-btn-to-rna", "rna-btn-to-dna", "rna-btn-clear");
        bindSeqHelpers("rna-seq2", "rna-btn-clean2", "rna-btn-to-rna2", "rna-btn-to-dna2", "rna-btn-clear2");

        $("rna-btn-add-roi").addEventListener("click", addRnaRoiQuery);
        $("rna-roi-seq").addEventListener("keydown", (e) => {
            if (e.key === "Enter") {
                e.preventDefault();
                addRnaRoiQuery();
            }
        });

        document.querySelectorAll(".rna-temp-preset").forEach((btn) => {
            btn.addEventListener("click", () => {
                $("rna-temp").value = btn.getAttribute("data-temp");
            });
        });

        $("rna-btn-run").addEventListener("click", runRnaPrediction);
        $("rna-btn-cancel").addEventListener("click", async () => {
            if (!state.rna.running || !state.rna.jobId) return;
            $("rna-btn-cancel").disabled = true;
            $("rna-btn-cancel").textContent = "中断中...";
            await api().cancel_job(state.rna.jobId);
        });
        $("rna-color-mode").addEventListener("change", () => {
            renderRnaMainFornac();
        });
        $("rna-btn-fornac-reset").addEventListener("click", () => {
            window.NucleoFornac.resetView($("rna-fornac-container"));
        });
        $("rna-btn-fornac-svg").addEventListener("click", async () => {
            const svg = window.NucleoFornac.exportSvg($("rna-fornac-container"));
            if (!svg) return;
            await api().save_text_file("nucleic_structure.svg", svg, "SVG ファイル", "*.svg");
        });
        $("rna-btn-copy-fasta-db").addEventListener("click", async () => {
            if (!state.rna.activeFold) return;
            const fastaDb = buildFastaDotBracket(state.rna.activeFold);
            await copyToClipboard(fastaDb);
            flashCopyButton($("rna-btn-copy-fasta-db"));
            showToast("FASTA + Dot-Bracket をコピーしました");
        });
        $("rna-btn-copy-db").addEventListener("click", async () => {
            if (!state.rna.activeFold) return;
            await copyToClipboard(state.rna.activeFold.dot_bracket);
            flashCopyButton($("rna-btn-copy-db"));
        });

        $("rna-access-canvas").addEventListener("mousemove", onHoverAccessGraph);
        $("rna-dotplot-canvas").addEventListener("mousemove", onHoverDotPlot);

        setComplexMode("single");
    }

    function updateRnaSeqLen() {
        const clean1 = $("rna-seq").value.replace(/\[.*?\]/g, "").replace(/\s+/g, "");
        const clean2 = $("rna-seq2").value.replace(/\[.*?\]/g, "").replace(/\s+/g, "");
        $("rna-seq-len").textContent = "長さ: " + clean1.length + " nt";
        $("rna-seq2-len").textContent = "長さ: " + clean2.length + " nt";

        const hint = $("rna-constraint-hint");
        const l1 = clean1.length;
        if (state.rna.complexMode === "single") {
            hint.textContent = l1 > 0
                ? "位置番号 (1-based): 1〜" + l1 + "（空欄の項目は無視されます）"
                : "位置番号 (1-based): 1〜配列長（空欄の項目は無視されます）";
        } else {
            const l2 = state.rna.complexMode === "homodimer" ? l1 : clean2.length;
            if (l1 > 0 && l2 > 0) {
                hint.textContent =
                    "位置番号 (1-based): 鎖1 = 1〜" + l1 + " / 鎖2 = " + (l1 + 1) + "〜" + (l1 + l2);
            } else {
                hint.textContent = "位置番号 (1-based): 鎖1 = 1〜L1 / 鎖2 = (L1+1)〜(L1+L2)";
            }
        }
    }

    function addRnaRoiQuery() {
        const rawSeq = ($("rna-roi-seq").value || "").replace(/\[.*?\]/g, "").replace(/\s+/g, "").toUpperCase();
        if (!rawSeq) {
            showErrorModal("ROI 入力エラー", "ハイライトしたい塩基配列を入力してください（例: AUG, GAAGAA）。");
            return;
        }
        if (!/^[ATGUC]+$/.test(rawSeq)) {
            showErrorModal("ROI 入力エラー", "注目配列には A, T, G, C, U のみを使用してください。");
            return;
        }
        const labelInput = ($("rna-roi-label").value || "").trim();
        const name = labelInput || ("ROI(" + rawSeq + ")");
        const normKey = rawSeq.replace(/T/g, "U");
        if (state.rna.roiQueries.some((q) => q.normKey === normKey && q.name === name)) {
            $("rna-roi-seq").value = "";
            $("rna-roi-label").value = "";
            return;
        }
        const color = ROI_PALETTE[state.rna.roiQueries.length % ROI_PALETTE.length];
        state.rna.roiQueries.push({
            sequence: rawSeq,
            normKey: normKey,
            name: name,
            color: color,
        });
        $("rna-roi-seq").value = "";
        $("rna-roi-label").value = "";
        renderRnaRoiChips();
        if (state.rna.lastResult) {
            recomputeRoisFromLastResult();
            renderRnaSummaryAndRois(state.rna.lastResult);
            renderActiveRnaSubtab();
        }
    }

    function renderRnaRoiChips() {
        const wrap = $("rna-roi-list");
        wrap.innerHTML = "";
        state.rna.roiQueries.forEach((q, idx) => {
            const chip = document.createElement("span");
            chip.className = "roi-chip";
            chip.innerHTML =
                '<span class="roi-chip-dot" style="background:' + q.color + ';"></span>' +
                "<span>" + escapeHtml(q.name) + ' <span class="mono">[' + escapeHtml(q.sequence) + "]</span></span>" +
                '<button type="button" class="roi-chip-del" title="削除">×</button>';
            chip.querySelector(".roi-chip-del").addEventListener("click", () => {
                state.rna.roiQueries.splice(idx, 1);
                renderRnaRoiChips();
                if (state.rna.lastResult) {
                    recomputeRoisFromLastResult();
                    renderRnaSummaryAndRois(state.rna.lastResult);
                    renderActiveRnaSubtab();
                }
            });
            wrap.appendChild(chip);
        });
    }

    function recomputeRoisFromLastResult() {
        const res = state.rna.lastResult;
        if (!res || !res.result) {
            state.rna.matchedRois = [];
            return;
        }
        const r = res.result;
        const s1 = (r.seq1 || r.sequence || "").toUpperCase().replace(/T/g, "U");
        const s2 = (r.seq2 || "").toUpperCase().replace(/T/g, "U");
        const hasTwo = Boolean(s2);
        const probs = Array.isArray(r.unpaired_probs) ? r.unpaired_probs : [];
        const pairedSet = new Set();
        const pkSet = new Set();
        (r.pairs || []).forEach((bp) => {
            pairedSet.add(bp.i);
            pairedSet.add(bp.j);
            if (bp.level >= 1) {
                pkSet.add(bp.i);
                pkSet.add(bp.j);
            }
        });

        const matched = [];
        state.rna.roiQueries.forEach((q) => {
            const mot = q.sequence.toUpperCase().replace(/T/g, "U");
            if (!mot) return;
            const hits = [];
            [
                { label: "鎖1", seq: s1, offset: 0 },
                { label: "鎖2", seq: s2, offset: s1.length },
            ].forEach((part) => {
                if (!part.seq) return;
                let cur = 0;
                while (hits.length < 20) {
                    const idx = part.seq.indexOf(mot, cur);
                    if (idx === -1) break;
                    hits.push({ strand: part.label, start: part.offset + idx + 1, end: part.offset + idx + mot.length });
                    cur = idx + 1;
                }
            });
            const multi = hits.length > 1;
            hits.forEach((h, k) => {
                let lbl = multi ? q.name + " #" + (k + 1) : q.name;
                if (hasTwo) lbl += " (" + h.strand + ")";
                let unpairedSum = 0;
                let pairedCnt = 0;
                let pkCnt = 0;
                const len = Math.max(1, h.end - h.start + 1);
                for (let p = h.start; p <= h.end; p++) {
                    if (probs.length >= p) unpairedSum += probs[p - 1];
                    else if (!pairedSet.has(p)) unpairedSum += 1;
                    if (pairedSet.has(p)) pairedCnt += 1;
                    if (pkSet.has(p)) pkCnt += 1;
                }
                matched.push({
                    name: lbl,
                    start: h.start,
                    end: h.end,
                    color: q.color,
                    mean_unpaired_prob: unpairedSum / len,
                    paired_bases_in_structure: pairedCnt,
                    pseudoknot_bases: pkCnt,
                });
            });
        });
        state.rna.matchedRois = matched;
        res.rois = matched;
    }

    async function runRnaPrediction() {
        if (state.rna.running) return;
        const complexMode = state.rna.complexMode;
        const naRaw = $("rna-na-type").value;
        let nucleicAcid = naRaw;
        let strand1Na = naRaw;
        let strand2Na = naRaw;
        if (complexMode === "heterodimer" && naRaw.includes("+")) {
            const parts = naRaw.split("+");
            strand1Na = parts[0];
            strand2Na = parts[1];
            nucleicAcid = strand1Na;
        }

        const payload = {
            complex_mode: complexMode,
            sequence: $("rna-seq").value,
            sequence2: complexMode === "heterodimer" ? $("rna-seq2").value : "",
            nucleic_acid: nucleicAcid,
            strand1_na: strand1Na,
            strand2_na: strand2Na,
            mode: $("rna-mode").value,
            temperature_c: parseFloat($("rna-temp").value),
            roi_queries: state.rna.roiQueries.map((q) => ({
                sequence: q.sequence,
                name: q.name,
                color: q.color,
            })),
            max_distance_mode: $("rna-max-dist").value,
            ss_spec: $("rna-ss-spec").value,
            pairs_spec: $("rna-pairs-spec").value,
            forbid_spec: $("rna-forbid-spec").value,
        };

        const startRes = await api().start_rna_prediction(payload);
        if (!startRes.ok) {
            if (startRes.needs_setup) {
                if (await showConfirmModal("外部ツール設定", startRes.error + "\n\n外部ツール設定画面を開きますか？", { okText: "設定を開く" })) {
                    await openExtToolsModal();
                }
            } else {
                showErrorModal("入力エラー", startRes.error || "入力を確認してください。");
            }
            return;
        }

        $("rna-seq").value = startRes.cleaned_sequence;
        if (complexMode === "heterodimer") {
            $("rna-seq2").value = startRes.cleaned_sequence2 || "";
        }
        updateRnaSeqLen();

        state.rna.running = true;
        state.rna.jobId = startRes.job_id;
        $("rna-btn-run").disabled = true;
        $("rna-btn-run").textContent = "解析中...";
        $("rna-btn-cancel").style.display = "inline-flex";
        $("rna-btn-cancel").disabled = false;
        $("rna-btn-cancel").textContent = "キャンセル";
        $("rna-spinner").classList.add("active");
        $("rna-status-text").textContent = "解析中... 構造予測を実行しています";
        $("rna-status-text").style.color = "#0284c7";

        const poll = async () => {
            const job = await api().poll_job(startRes.job_id);
            if (job.status === "running" || job.status === "cancelling") {
                const sec = typeof job.elapsed_sec === "number" ? " (" + job.elapsed_sec.toFixed(1) + "秒)" : "";
                $("rna-status-text").textContent = "解析中... " + (job.progress || "") + sec;
                setTimeout(poll, 80);
                return;
            }
            state.rna.running = false;
            state.rna.jobId = null;
            $("rna-spinner").classList.remove("active");
            $("rna-btn-run").disabled = false;
            $("rna-btn-run").textContent = "構造予測を実行";
            $("rna-btn-cancel").style.display = "none";

            if (job.status === "cancelled") {
                $("rna-status-text").textContent = "⏹ 構造予測をキャンセルしました";
                $("rna-status-text").style.color = "#d97706";
                return;
            }

            if (job.status === "error") {
                $("rna-status-text").textContent = "✖ エラー終了";
                $("rna-status-text").style.color = "#dc2626";
                showErrorModal("構造予測エラー", job.error);
                return;
            }

            const res = job.result;
            state.rna.lastResult = res;
            state.rna.activeFold = res.result;
            state.rna.matchedRois = res.rois || [];
            renderRnaSummaryAndRois(res);
            renderRnaSuboptAndText(res.result);
            renderActiveRnaSubtab();

            const warnCount = (res.result.warnings || []).length;
            const warnSuffix = warnCount > 0 ? " (注意: " + warnCount + "件)" : "";
            $("rna-status-text").textContent =
                "✔ 完了 (" + res.timestamp + " / " + res.elapsed_sec.toFixed(2) + "秒)" + warnSuffix;
            $("rna-status-text").style.color = "#16a34a";
        };
        setTimeout(poll, 40);
    }

    function renderRnaSummaryAndRois(res) {
        const r = res.result;
        const dgText = r.energy_kcal !== null && r.energy_kcal !== undefined
            ? r.energy_kcal.toFixed(2) + " kcal/mol"
            : "算出なし (" + r.mode + ")";

        const modeLabelMap = {
            single: "一本鎖",
            homodimer: "ホモ二量体",
            heterodimer: r.is_hybrid ? "ヘテロ複合体 (DNA-RNAハイブリッド)" : "ヘテロ複合体",
        };
        const lenStr = r.strand_break
            ? r.seq1.length + " + " + r.seq2.length + " nt"
            : r.sequence.length + " nt";
        const pairStr = r.strand_break
            ? "総塩基対: " + r.pairs.length + " (分子間: " + r.intermolecular_count + " / 鎖内: " + (r.intramolecular_1_count + r.intramolecular_2_count) + ")"
            : "総塩基対: " + r.pairs.length + " (PK交差対: " + r.pk_count + ")";

        let summary =
            (modeLabelMap[res.complex_mode] || "構造") +
            " | 長さ: " + lenStr +
            " | 温度: " + r.temperature_c.toFixed(1) + "°C" +
            " | ΔG: " + dgText +
            " | " + pairStr;
        if (res.constraints_applied) {
            summary += " | [制約適用]";
        }
        $("rna-summary").textContent = summary;

        const wrap = $("rna-roi-res-wrap");
        const tbody = $("rna-roi-res-tbody");
        tbody.innerHTML = "";
        if (!state.rna.roiQueries || state.rna.roiQueries.length === 0) {
            wrap.style.display = "none";
            return;
        }
        wrap.style.display = "block";
        const items = state.rna.matchedRois || [];
        if (items.length === 0) {
            tbody.innerHTML =
                '<tr><td colspan="5" style="text-align:center; color:#64748b;">指定された注目配列 (ROI) は見つかりませんでした。</td></tr>';
            return;
        }
        items.forEach((acc) => {
            const len = Math.max(1, acc.end - acc.start + 1);
            const hasProbs = r.unpaired_probs && r.unpaired_probs.length > 0;
            const pctStr = (acc.mean_unpaired_prob * 100).toFixed(1) + "%" + (hasProbs ? "" : " (構造比)");
            const tr = document.createElement("tr");
            tr.innerHTML =
                '<td><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:' +
                (acc.color || "#f59e0b") + ';margin-right:5px;"></span>' +
                escapeHtml(acc.name) + "</td>" +
                "<td>" + acc.start + "-" + acc.end + "</td>" +
                "<td><strong>" + pctStr + "</strong></td>" +
                "<td>" + acc.paired_bases_in_structure + "/" + len + "</td>" +
                "<td>" + acc.pseudoknot_bases + "</td>";
            tbody.appendChild(tr);
        });
    }

    function buildFastaDotBracket(fold) {
        if (!fold) return "";
        const tempStr =
            fold.temperature_c !== undefined && fold.temperature_c !== null
                ? Number(fold.temperature_c).toFixed(1)
                : "26.0";
        const modeStr = String(fold.mode || "fold").toUpperCase();
        if (fold.seq2) {
            const s1 = String(fold.seq1 || "");
            const s2 = String(fold.seq2 || "");
            const seqLine = s1 + "&" + s2;
            let dbLine = String(fold.dot_bracket || "");
            if (!dbLine.includes("&")) {
                const sb = Number(fold.strand_break);
                if (Number.isInteger(sb) && sb > 0 && sb < dbLine.length) {
                    dbLine = dbLine.slice(0, sb) + "&" + dbLine.slice(sb);
                }
            }
            const header = ">NucleoStudio_Complex_" + tempStr + "C_" + modeStr;
            return header + "\n" + seqLine + "\n" + dbLine;
        }
        const naLabel = String(fold.strand1_type || fold.nucleic_acid || "RNA").toUpperCase();
        const header = ">NucleoStudio_" + naLabel + "_" + tempStr + "C_" + modeStr;
        return header + "\n" + String(fold.sequence || "") + "\n" + String(fold.dot_bracket || "");
    }

    function renderRnaSuboptAndText(fold) {
        const subWrap = $("rna-subopt-wrap");
        const tbody = $("rna-subopt-tbody");
        tbody.innerHTML = "";
        const subs = fold.suboptimal_structures || [];
        if (subs.length > 1) {
            subWrap.style.display = "block";
            subs.forEach((st, idx) => {
                const tr = document.createElement("tr");
                tr.className = "clickable" + (idx === 0 ? " selected" : "");
                const eStr = st.energy_kcal !== null && st.energy_kcal !== undefined ? st.energy_kcal.toFixed(2) : "-";
                tr.innerHTML =
                    "<td>" + st.index + "</td>" +
                    "<td>" + eStr + "</td>" +
                    "<td>" + st.pairs_count + "</td>" +
                    "<td>" + st.pk_count + "</td>" +
                    '<td class="mono" style="font-size:11px;">' + escapeHtml(st.dot_bracket) + "</td>";
                tr.addEventListener("click", () => {
                    tbody.querySelectorAll("tr").forEach((r) => r.classList.remove("selected"));
                    tr.classList.add("selected");
                    state.rna.activeFold = Object.assign({}, fold, {
                        dot_bracket: st.dot_bracket,
                        energy_kcal: st.energy_kcal,
                        strand_break: st.strand_break !== undefined && st.strand_break !== null ? st.strand_break : fold.strand_break,
                    });
                    renderRnaMainFornac();
                });
                tbody.appendChild(tr);
            });
        } else {
            subWrap.style.display = "none";
        }

        const lines = [];
        if (fold.seq2) {
            lines.push("鎖 1 (" + fold.seq1.length + " nt / " + fold.strand1_type + "): " + fold.seq1);
            lines.push("鎖 2 (" + fold.seq2.length + " nt / " + fold.strand2_type + "): " + fold.seq2);
            if (fold.ascii_structure) {
                lines.push("", "分子間結合アラインメント:", fold.ascii_structure);
            }
        } else {
            lines.push("配列 (" + fold.sequence.length + " nt / " + fold.strand1_type + "):", fold.sequence);
        }
        lines.push("", "拡張 Dot-Bracket ( ()=通常, []/{}=シュードノット, &=鎖区切り ):", fold.dot_bracket);
        if (fold.warnings && fold.warnings.length > 0) {
            lines.push("", "注意事項:");
            fold.warnings.forEach((w) => lines.push("  - " + w));
        }
        const eng = state.rna.lastResult && state.rna.lastResult.engine_info;
        if (eng && eng.exe_dir) {
            const verTxt = eng.version ? "v" + eng.version : "(version不明)";
            const srcTxt = eng.using_configured_dir ? "指定フォルダ" : "自動検出";
            lines.push("", "使用エンジン: RNAstructure " + verTxt + " [" + srcTxt + "] (" + eng.exe_dir + ")");
        }
        $("rna-text-output").textContent = lines.join("\n");
    }

    function renderActiveRnaSubtab() {
        if (!state.rna.lastResult) return;
        if ($("rna-sub-2d").classList.contains("active")) {
            renderRnaMainFornac();
        } else if ($("rna-sub-access").classList.contains("active")) {
            drawAccessibilityGraph();
        } else if ($("rna-sub-dotplot").classList.contains("active")) {
            drawDotPlot();
        }
    }

    function renderRnaMainFornac() {
        const fold = state.rna.activeFold;
        if (!fold) return;
        let colorMode = $("rna-color-mode").value;
        const hasProbs = Array.isArray(fold.unpaired_probs) && fold.unpaired_probs.length > 0;
        if (colorMode === "accessibility" && !hasProbs) {
            colorMode = fold.strand_break ? "strands" : "structure";
        } else if (colorMode === "strands" && !fold.strand_break) {
            colorMode = "structure";
        } else if (colorMode === "roi" && (!state.rna.matchedRois || state.rna.matchedRois.length === 0)) {
            colorMode = fold.strand_break ? "strands" : "structure";
        }

        const rois = (state.rna.matchedRois || []).map((sc) => ({
            name: sc.name,
            start: sc.start,
            end: sc.end,
            color: sc.color || "#f59e0b",
        }));

        window.NucleoFornac.render($("rna-fornac-container"), {
            seq1: fold.seq1 || fold.sequence,
            seq2: fold.seq2 || "",
            dotBracket: fold.dot_bracket,
            strandBreak: fold.strand_break,
            colorMode: colorMode,
            unpairedProbs: fold.unpaired_probs,
            rois: rois,
            name: fold.seq2 ? "Complex" : "NucleicAcid",
            applyForce: true,
        });
    }

    // ------------------------------------------------------------------------
    // 露出度グラフ & ドットプロット (HTML5 Canvas)
    // ------------------------------------------------------------------------
    function drawAccessibilityGraph() {
        const canvas = $("rna-access-canvas");
        const res = state.rna.lastResult;
        if (!canvas) return;
        const w = Math.max(360, canvas.parentElement.clientWidth - 14);
        const h = Math.max(240, canvas.parentElement.clientHeight - 36);
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, w, h);

        if (!res || !res.result || !res.result.unpaired_probs || !res.result.unpaired_probs.length) {
            ctx.fillStyle = "#64748b";
            ctx.font = "13px sans-serif";
            ctx.textAlign = "center";
            const msg = res && res.result && res.result.is_hybrid
                ? "DNA-RNA ハイブリッドモードでは一本鎖確率グラフは非対応です。"
                : "一本鎖確率データがありません（ProbKnot / MEA 等の分配関数ベースで表示されます）。";
            ctx.fillText(msg, w / 2, h / 2);
            return;
        }

        const u = res.result;
        const probs1 = u.unpaired_probs;
        const n = u.sequence.length;
        const left = 52, right = w - 24, top = 28, bottom = h - 38;
        const pw = right - left, ph = bottom - top;

        [0, 25, 50, 75, 100].forEach((pct) => {
            const y = bottom - (pct / 100) * ph;
            ctx.beginPath();
            ctx.setLineDash([3, 3]);
            ctx.strokeStyle = "#e2e8f0";
            ctx.moveTo(left, y);
            ctx.lineTo(right, y);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = "#64748b";
            ctx.font = "11px Consolas, monospace";
            ctx.textAlign = "right";
            ctx.fillText(pct + "%", left - 6, y + 4);
        });

        (state.rna.matchedRois || []).forEach((sc) => {
            const x1 = left + ((Math.max(1, sc.start) - 1) * pw) / Math.max(1, n - 1);
            const x2 = left + ((Math.min(n, sc.end) - 1) * pw) / Math.max(1, n - 1);
            ctx.fillStyle = "rgba(254, 243, 199, 0.7)";
            ctx.fillRect(x1, top, Math.max(3, x2 - x1), ph);
            ctx.strokeStyle = sc.color || "#f59e0b";
            ctx.strokeRect(x1, top, Math.max(3, x2 - x1), ph);
            ctx.fillStyle = "#b45309";
            ctx.font = "bold 11px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText(sc.name, (x1 + x2) / 2, top + 14);
        });

        if (u.strand_break && u.strand_break > 0 && u.strand_break < n) {
            const bx = left + ((u.strand_break - 0.5) * pw) / Math.max(1, n - 1);
            ctx.beginPath();
            ctx.setLineDash([5, 4]);
            ctx.strokeStyle = "#10b981";
            ctx.lineWidth = 1.5;
            ctx.moveTo(bx, top);
            ctx.lineTo(bx, bottom);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.lineWidth = 1;
            ctx.fillStyle = "#047857";
            ctx.font = "bold 11px sans-serif";
            ctx.textAlign = "center";
            ctx.fillText("鎖1 | 鎖2", bx, top + 26);
        }

        ctx.strokeStyle = "#475569";
        ctx.strokeRect(left, top, pw, ph);

        ctx.beginPath();
        ctx.strokeStyle = "#2563eb";
        ctx.lineWidth = 2;
        probs1.slice(0, n).forEach((p, idx) => {
            const x = left + (idx * pw) / Math.max(1, n - 1);
            const y = bottom - Math.max(0, Math.min(1, p)) * ph;
            if (idx === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
        });
        ctx.stroke();

        const step = Math.max(10, Math.floor((n / 10 / 10 + 1)) * 10);
        ctx.fillStyle = "#475569";
        ctx.font = "11px Consolas, monospace";
        ctx.textAlign = "center";
        for (let pos = 1; pos <= n; pos++) {
            if (pos === 1 || pos === n || pos % step === 0) {
                const x = left + ((pos - 1) * pw) / Math.max(1, n - 1);
                ctx.fillText(String(pos), x, bottom + 15);
            }
        }
    }

    function onHoverAccessGraph(e) {
        const res = state.rna.lastResult;
        if (!res || !res.result || !res.result.unpaired_probs || !res.result.unpaired_probs.length) return;
        const canvas = $("rna-access-canvas");
        const rect = canvas.getBoundingClientRect();
        const x = e.clientX - rect.left;
        const left = 52, right = canvas.width - 24;
        if (x < left || x > right) return;
        const u = res.result;
        const n = u.sequence.length;
        const pos = Math.round(((x - left) / Math.max(1, right - left)) * (n - 1)) + 1;
        const p1 = (u.unpaired_probs[pos - 1] || 0) * 100;
        const base = u.sequence[pos - 1] || "";
        let posLabel = "位置 " + pos;
        if (u.strand_break) {
            posLabel = pos <= u.strand_break
                ? "鎖1:" + pos + " (通し" + pos + ")"
                : "鎖2:" + (pos - u.strand_break) + " (通し" + pos + ")";
        }
        $("rna-access-status").textContent = posLabel + " (" + base + ") | 一本鎖確率: " + p1.toFixed(1) + "%";
    }

    function drawDotPlot() {
        const canvas = $("rna-dotplot-canvas");
        const res = state.rna.lastResult;
        if (!canvas) return;
        const w = Math.max(300, canvas.parentElement.clientWidth - 14);
        const h = Math.max(260, canvas.parentElement.clientHeight - 36);
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, w, h);

        if (!res || !res.result) return;
        const u = res.result;
        const n = u.sequence.length;
        const side = Math.max(140, Math.min(w - 80, h - 55));
        const x0 = (w - side) / 2, y0 = 20;
        const cell = side / Math.max(1, n);

        ctx.fillStyle = "#f8fafc";
        ctx.fillRect(x0, y0, side, side);
        ctx.strokeStyle = "#475569";
        ctx.strokeRect(x0, y0, side, side);
        ctx.beginPath();
        ctx.strokeStyle = "#cbd5e1";
        ctx.moveTo(x0, y0);
        ctx.lineTo(x0 + side, y0 + side);
        ctx.stroke();

        // 2鎖区切りガイドライン
        if (u.strand_break && u.strand_break > 0 && u.strand_break < n) {
            const splitPx = u.strand_break * cell;
            ctx.beginPath();
            ctx.setLineDash([4, 3]);
            ctx.strokeStyle = "#10b981";
            ctx.moveTo(x0 + splitPx, y0);
            ctx.lineTo(x0 + splitPx, y0 + side);
            ctx.moveTo(x0, y0 + splitPx);
            ctx.lineTo(x0 + side, y0 + splitPx);
            ctx.stroke();
            ctx.setLineDash([]);
        }

        // 上三角: 塩基対確率
        (u.pair_probs || []).forEach((item) => {
            if (item.p < 0.01) return;
            const cx = x0 + (item.j - 0.5) * cell;
            const cy = y0 + (item.i - 0.5) * cell;
            const sz = Math.max(2, cell * 0.9 * Math.sqrt(item.p));
            ctx.fillStyle = item.p > 0.5 ? "#dc2626" : "#2563eb";
            ctx.globalAlpha = Math.max(0.25, item.p);
            ctx.fillRect(cx - sz / 2, cy - sz / 2, sz, sz);
        });
        ctx.globalAlpha = 1.0;

        // 下三角: 予測構造ペア
        (u.pairs || []).forEach((bp) => {
            const cx = x0 + (bp.i - 0.5) * cell;
            const cy = y0 + (bp.j - 0.5) * cell;
            const sz = Math.max(2.5, cell * 0.9);
            ctx.fillStyle = bp.level >= 1 ? "#dc2626" : "#1d4ed8";
            ctx.fillRect(cx - sz / 2, cy - sz / 2, sz, sz);
        });
    }

    function onHoverDotPlot(e) {
        const res = state.rna.lastResult;
        if (!res || !res.result) return;
        const canvas = $("rna-dotplot-canvas");
        const rect = canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const my = e.clientY - rect.top;
        const u = res.result;
        const n = u.sequence.length;
        const side = Math.max(140, Math.min(canvas.width - 80, canvas.height - 55));
        const x0 = (canvas.width - side) / 2, y0 = 20;
        if (mx < x0 || mx > x0 + side || my < y0 || my > y0 + side) return;
        const col = Math.floor(((mx - x0) / side) * n) + 1;
        const row = Math.floor(((my - y0) / side) * n) + 1;
        if (row >= 1 && row <= n && col >= 1 && col <= n && row !== col) {
            const i = Math.min(row, col), j = Math.max(row, col);
            const hit = (u.pair_probs || []).find((p) => p.i === i && p.j === j);
            const pct = hit ? (hit.p * 100).toFixed(1) : "0.0";
            const seq = u.sequence;
            const pairType = u.strand_break
                ? (i <= u.strand_break && j > u.strand_break ? " [分子間]" : " [分子内]")
                : "";
            $("rna-dotplot-status").textContent =
                "ペア (" + i + " " + seq[i - 1] + ", " + j + " " + seq[j - 1] + ")" + pairType + " | アンサンブル確率: " + pct + "%";
        }
    }

    // Boot
    window.addEventListener("pywebviewready", initApp);
    if (window.pywebview && window.pywebview.api) {
        initApp();
    }
})();
