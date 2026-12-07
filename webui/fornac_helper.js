/* ============================================================================
 * NucleoStudio - webui/fornac_helper.js
 * fornac (v1.1.8) をラップし、単鎖・2鎖ダイマー・シュードノット・ROI・露出度色分けを統一描画
 * ============================================================================ */
(function (global) {
    "use strict";

    let _autoId = 0;
    const _instances = new WeakMap();

    const BASE_PALETTE = {
        A: "#22c55e",
        U: "#ef4444",
        T: "#ef4444",
        G: "#f59e0b",
        C: "#3b82f6",
        N: "#94a3b8",
    };

    function _ensureId(el) {
        if (!el.id) {
            _autoId += 1;
            el.id = "nucleo-fornac-" + _autoId;
        }
        return el.id;
    }

    function _probToHex(p) {
        const clamped = Math.max(0, Math.min(1, Number(p) || 0));
        let r, g, b;
        if (clamped < 0.5) {
            const t = clamped / 0.5;
            r = Math.round(59 + (234 - 59) * t);
            g = Math.round(130 + (179 - 130) * t);
            b = Math.round(246 + (8 - 246) * t);
        } else {
            const t = (clamped - 0.5) / 0.5;
            r = Math.round(234 + (220 - 234) * t);
            g = Math.round(179 + (38 - 179) * t);
            b = Math.round(8 + (38 - 8) * t);
        }
        const hex = (v) => v.toString(16).padStart(2, "0");
        return "#" + hex(r) + hex(g) + hex(b);
    }

    function _normalizeInputs(opts) {
        const s1 = (opts.seq1 || opts.sequence || "").trim().toUpperCase();
        const s2 = (opts.seq2 || "").trim().toUpperCase();
        const sb = Number.isInteger(opts.strandBreak) ? opts.strandBreak : null;

        let seqForFornac = s1;
        let structForFornac = (opts.dotBracket || "").trim();

        if (s2) {
            seqForFornac = s1 + "&" + s2;
            if (!structForFornac) {
                structForFornac = ".".repeat(s1.length) + "&" + ".".repeat(s2.length);
            } else if (!structForFornac.includes("&")) {
                const splitAt = sb && sb > 0 && sb < structForFornac.length ? sb : s1.length;
                structForFornac =
                    structForFornac.slice(0, splitAt) + "&" + structForFornac.slice(splitAt);
            }
        } else if (sb && sb > 0 && sb < s1.length) {
            seqForFornac = s1.slice(0, sb) + "&" + s1.slice(sb);
            if (!structForFornac) {
                structForFornac = ".".repeat(sb) + "&" + ".".repeat(s1.length - sb);
            } else if (!structForFornac.includes("&")) {
                structForFornac = structForFornac.slice(0, sb) + "&" + structForFornac.slice(sb);
            }
        } else if (!structForFornac && seqForFornac) {
            structForFornac = ".".repeat(seqForFornac.length);
        }

        return { seqForFornac, structForFornac, rawCleanSeq: s1 + s2 };
    }

    function _buildCustomColorsText(colorMode, rawSeq, opts) {
        const n = rawSeq.length;
        if (n === 0) return "";

        if (colorMode === "sequence") {
            const tokens = [];
            for (let i = 0; i < n; i++) {
                const c = BASE_PALETTE[rawSeq[i]] || "#94a3b8";
                tokens.push((i + 1) + ":" + c);
            }
            return tokens.join(" ");
        }

        if (colorMode === "accessibility") {
            const probs = Array.isArray(opts.unpairedProbs) ? opts.unpairedProbs : [];
            if (probs.length === 0) return "";
            const tokens = [];
            for (let i = 0; i < n; i++) {
                const p = i < probs.length ? probs[i] : 0.5;
                tokens.push((i + 1) + ":" + _probToHex(p));
            }
            return tokens.join(" ");
        }

        if (colorMode === "strands") {
            const sb = Number.isInteger(opts.strandBreak) ? opts.strandBreak : null;
            if (!sb || sb <= 0 || sb >= n) return "";
            return "1-" + sb + ":#3b82f6 " + (sb + 1) + "-" + n + ":#10b981";
        }

        if (colorMode === "roi" || colorMode === "start_codon") {
            const rois = Array.isArray(opts.rois) ? opts.rois : [];
            const tokens = ["1-" + n + ":#cbd5e1"];
            rois.forEach((roi) => {
                const s = Math.max(1, Number(roi.start) || 1);
                const e = Math.min(n, Number(roi.end) || s);
                if (s <= e) {
                    tokens.push(s + "-" + e + ":" + (roi.color || "#f59e0b"));
                }
            });
            return tokens.join(" ");
        }

        return "";
    }

    const SVG_NS = "http://www.w3.org/2000/svg";
    const BP_CLASSES = ["bp-wc", "bp-gc", "bp-au", "bp-wobble", "bp-noncanonical"];

    function _classifyBasePair(baseA, baseB) {
        const a = String(baseA || "").toUpperCase();
        const b = String(baseB || "").toUpperCase();
        const pair = a + b;
        if (pair === "GC" || pair === "CG") {
            return { kind: "wc-gc", category: "wc", label: "Watson-Crick (G-C)" };
        }
        if (pair === "AU" || pair === "UA" || pair === "AT" || pair === "TA") {
            return { kind: "wc-au", category: "wc", label: "Watson-Crick (" + a + "-" + b + ")" };
        }
        if (pair === "GU" || pair === "UG" || pair === "GT" || pair === "TG") {
            return { kind: "wobble", category: "wobble", label: "Wobble (" + a + "·" + b + ")" };
        }
        return { kind: "noncanonical", category: "noncanonical", label: "Non-canonical (" + a + "-" + b + ")" };
    }

    function _getClasses(el) {
        const raw = (el.getAttribute && el.getAttribute("class")) || "";
        return raw.split(/\s+/).filter(Boolean);
    }

    function _setClasses(el, clsList) {
        el.setAttribute("class", clsList.join(" "));
    }

    function _hasClass(el, cls) {
        return _getClasses(el).includes(cls);
    }

    function _decorateBasePairs(containerEl, container) {
        if (!containerEl) return null;
        const svgEl = containerEl.querySelector("svg");
        if (!svgEl) return null;

        const links = svgEl.querySelectorAll(
            'line.link[link_type="basepair"], line.link[link_type="pseudoknot"], line.link[link_type="intermolecule"]'
        );
        if (!links || links.length === 0) return null;

        const linkParent = links[0].parentNode;
        const zoomLayer = linkParent && linkParent.parentNode;
        let markerGroup = zoomLayer ? zoomLayer.querySelector("g.bp-markers-layer") : null;
        if (!markerGroup && zoomLayer) {
            markerGroup = document.createElementNS(SVG_NS, "g");
            markerGroup.setAttribute("class", "bp-markers-layer");
            markerGroup.setAttribute("pointer-events", "none");
            zoomLayer.insertBefore(markerGroup, linkParent.nextSibling);
        } else if (markerGroup) {
            while (markerGroup.firstChild) {
                markerGroup.removeChild(markerGroup.firstChild);
            }
        }

        const markerPairs = [];
        links.forEach((line) => {
            const d = line.__data__;
            if (!d || !d.source || !d.target) return;
            const src = d.source;
            const tgt = d.target;
            const info = _classifyBasePair(src.name, tgt.name);

            const nextClasses = _getClasses(line).filter((c) => !BP_CLASSES.includes(c));
            if (info.category === "wc") {
                nextClasses.push("bp-wc", info.kind === "wc-gc" ? "bp-gc" : "bp-au");
            } else if (info.category === "wobble") {
                nextClasses.push("bp-wobble");
            } else {
                nextClasses.push("bp-noncanonical");
            }
            _setClasses(line, nextClasses);

            const linkType = line.getAttribute("link_type") || d.linkType || "";
            let suffix = "";
            if (linkType === "pseudoknot") suffix = " [Pseudoknot]";
            else if (linkType === "intermolecule") suffix = " [Intermolecular]";
            const srcLabel = (src.name || "?") + (src.num != null ? src.num : "");
            const tgtLabel = (tgt.name || "?") + (tgt.num != null ? tgt.num : "");
            const titleText = srcLabel + " - " + tgtLabel + " (" + info.label + ")" + suffix;

            let titleEl = line.querySelector("title");
            if (!titleEl) {
                titleEl = document.createElementNS(SVG_NS, "title");
                line.appendChild(titleEl);
            }
            titleEl.textContent = titleText;

            if (markerGroup && (info.category === "wobble" || info.category === "noncanonical")) {
                const marker = document.createElementNS(SVG_NS, "circle");
                marker.setAttribute(
                    "class",
                    "bp-marker " + (info.category === "wobble" ? "bp-wobble-dot" : "bp-noncanonical-dot")
                );
                marker.setAttribute("r", "2.4");
                const mTitle = document.createElementNS(SVG_NS, "title");
                mTitle.textContent = titleText;
                marker.appendChild(mTitle);
                markerGroup.appendChild(marker);
                markerPairs.push({ line: line, marker: marker });
            }
        });

        function syncMarkers() {
            for (let i = 0; i < markerPairs.length; i++) {
                const pair = markerPairs[i];
                const line = pair.line;
                const d = line.__data__;
                let x1 = parseFloat(line.getAttribute("x1"));
                let y1 = parseFloat(line.getAttribute("y1"));
                let x2 = parseFloat(line.getAttribute("x2"));
                let y2 = parseFloat(line.getAttribute("y2"));
                if (Number.isNaN(x1) && d && d.source) x1 = Number(d.source.x);
                if (Number.isNaN(y1) && d && d.source) y1 = Number(d.source.y);
                if (Number.isNaN(x2) && d && d.target) x2 = Number(d.target.x);
                if (Number.isNaN(y2) && d && d.target) y2 = Number(d.target.y);
                if (Number.isFinite(x1) && Number.isFinite(y1) && Number.isFinite(x2) && Number.isFinite(y2)) {
                    pair.marker.setAttribute("cx", String((x1 + x2) / 2));
                    pair.marker.setAttribute("cy", String((y1 + y2) / 2));
                }
            }
        }

        syncMarkers();
        if (container && container.force && typeof container.force.on === "function") {
            container.force.on("tick.nucleoBp", syncMarkers);
        }
        return syncMarkers;
    }

    function clear(containerEl) {
        if (!containerEl) return;
        const prev = _instances.get(containerEl);
        if (prev && prev.container) {
            try {
                if (prev.container.force && typeof prev.container.force.on === "function") {
                    prev.container.force.on("tick.nucleoBp", null);
                }
                if (typeof prev.container.clearNodes === "function") {
                    prev.container.clearNodes();
                }
            } catch (_e) {
                // ignore cleanup errors
            }
        }
        _instances.delete(containerEl);
        containerEl.innerHTML = "";
    }

    function render(containerEl, opts) {
        if (!containerEl) return null;
        if (typeof global.fornac === "undefined" || typeof global.fornac.FornaContainer !== "function") {
            containerEl.innerHTML = '<div class="empty-placeholder">fornac ライブラリが読み込まれていません。</div>';
            return null;
        }

        const norm = _normalizeInputs(opts || {});
        if (!norm.seqForFornac) {
            clear(containerEl);
            containerEl.innerHTML = '<div class="empty-placeholder">表示する構造データがありません。</div>';
            return null;
        }

        clear(containerEl);
        const elemId = _ensureId(containerEl);
        const w = Math.max(360, containerEl.clientWidth || 620);
        const h = Math.max(280, containerEl.clientHeight || 420);

        const applyForce = opts.applyForce !== undefined ? Boolean(opts.applyForce) : true;
        const container = new global.fornac.FornaContainer("#" + elemId, {
            applyForce: applyForce,
            allowPanningAndZooming: true,
            initialSize: [w, h],
            labelInterval: opts.labelInterval || 10,
        });

        container.addRNA(norm.structForFornac, {
            sequence: norm.seqForFornac,
            name: opts.name || "NucleoStudio",
        });

        if (typeof container.setSize === "function") {
            container.setSize();
        }

        const colorMode = opts.colorMode || "structure";
        applyColorMode(containerEl, colorMode, {
            rawCleanSeq: norm.rawCleanSeq,
            unpairedProbs: opts.unpairedProbs,
            rois: opts.rois,
            container: container,
        });

        const syncMarkers = _decorateBasePairs(containerEl, container);

        const state = {
            container: container,
            opts: Object.assign({}, opts, { rawCleanSeq: norm.rawCleanSeq }),
            syncMarkers: syncMarkers,
        };
        _instances.set(containerEl, state);
        return container;
    }

    function applyColorMode(containerEl, colorMode, extra) {
        const state = _instances.get(containerEl);
        const container = (extra && extra.container) || (state && state.container);
        if (!container) return;

        const opts = Object.assign({}, state ? state.opts : {}, extra || {});
        const rawSeq = opts.rawCleanSeq || ((opts.seq1 || opts.sequence || "") + (opts.seq2 || "")).toUpperCase();

        if (colorMode === "structure" || colorMode === "positions") {
            if (typeof container.changeColorScheme === "function") {
                container.changeColorScheme(colorMode);
            }
            return;
        }

        const customText = _buildCustomColorsText(colorMode, rawSeq, opts);
        if (customText && typeof container.addCustomColorsText === "function") {
            container.addCustomColorsText(customText);
            if (typeof container.changeColorScheme === "function") {
                container.changeColorScheme("custom");
            }
        } else if (typeof container.changeColorScheme === "function") {
            container.changeColorScheme("structure");
        }
    }

    function resize(containerEl) {
        const state = _instances.get(containerEl);
        if (state && state.container && typeof state.container.setSize === "function") {
            try {
                state.container.setSize();
            } catch (_e) {
                // ignore
            }
        }
    }

    function resetView(containerEl) {
        const state = _instances.get(containerEl);
        if (!state || !state.opts) return;
        render(containerEl, state.opts);
    }

    function _parseDimension(raw, fallback) {
        if (raw !== null && raw !== undefined && !String(raw).includes("%")) {
            const v = parseFloat(raw);
            if (Number.isFinite(v) && v > 0) return v;
        }
        return fallback;
    }

    function exportSvg(containerEl) {
        if (!containerEl) return "";
        const svgEl = containerEl.querySelector("svg");
        if (!svgEl) return "";

        const state = _instances.get(containerEl);
        if (state && typeof state.syncMarkers === "function") {
            state.syncMarkers();
        }

        const clone = svgEl.cloneNode(true);
        const w = _parseDimension(svgEl.getAttribute("width"), svgEl.clientWidth || 620);
        const h = _parseDimension(svgEl.getAttribute("height"), svgEl.clientHeight || 420);
        clone.setAttribute("xmlns", SVG_NS);
        clone.setAttribute("width", String(w));
        clone.setAttribute("height", String(h));
        if (!clone.getAttribute("viewBox")) {
            clone.setAttribute("viewBox", "0 0 " + w + " " + h);
        }

        clone.querySelectorAll("g.brush, .drag_line, .drag_line_hidden, circle.outline_node, .transparent").forEach(
            (el) => el.remove()
        );

        clone.querySelectorAll('circle.node, circle[node_type="label"]').forEach((c) => {
            const isLabel = _hasClass(c, "label") || c.getAttribute("node_type") === "label";
            if (isLabel) {
                if (c.style && typeof c.style.removeProperty === "function") {
                    c.style.removeProperty("fill");
                }
                c.setAttribute("fill", "#ffffff");
                c.setAttribute("stroke", "none");
                c.setAttribute("stroke-width", "0");
            } else {
                const inlineFill = c.style && c.style.fill ? c.style.fill : "";
                if (inlineFill) {
                    c.setAttribute("fill", inlineFill);
                } else if (!c.getAttribute("fill")) {
                    c.setAttribute("fill", "#ffffff");
                }
                if (!c.getAttribute("stroke")) c.setAttribute("stroke", "#94a3b8");
                if (!c.getAttribute("stroke-width")) c.setAttribute("stroke-width", "1");
            }
        });

        clone.querySelectorAll("path.node").forEach((p) => {
            const d = (p.getAttribute("d") || "").trim();
            if (!d) {
                p.remove();
                return;
            }
            p.setAttribute("fill", "#64748b");
            p.setAttribute("stroke", "none");
        });

        clone.querySelectorAll("line.link").forEach((l) => {
            if (_hasClass(l, "bp-wobble")) {
                l.setAttribute("stroke", "#7c3aed");
                l.setAttribute("stroke-width", "2");
                l.setAttribute("stroke-opacity", "0.95");
                l.setAttribute("stroke-dasharray", "2,2.5");
            } else if (_hasClass(l, "bp-noncanonical")) {
                l.setAttribute("stroke", "#64748b");
                l.setAttribute("stroke-width", "1.8");
                l.setAttribute("stroke-opacity", "0.9");
                l.setAttribute("stroke-dasharray", "2,2.5");
            } else if (_hasClass(l, "pseudoknot")) {
                l.setAttribute("stroke", "#ea580c");
                l.setAttribute("stroke-width", "2");
                l.setAttribute("stroke-opacity", "0.9");
                l.setAttribute("stroke-dasharray", "4,2");
            } else if (_hasClass(l, "intermolecule")) {
                l.setAttribute("stroke", "#2563eb");
                l.setAttribute("stroke-width", "2");
                l.setAttribute("stroke-opacity", "0.9");
            } else if (_hasClass(l, "basepair")) {
                l.setAttribute("stroke", "#dc2626");
                l.setAttribute("stroke-width", "2");
                l.setAttribute("stroke-opacity", "0.9");
            } else if (_hasClass(l, "label_link")) {
                l.setAttribute("stroke", "#cbd5e1");
                l.setAttribute("stroke-width", "1.2");
                l.setAttribute("stroke-opacity", "0.9");
            } else {
                l.setAttribute("stroke", "#999999");
                l.setAttribute("stroke-width", "2");
                l.setAttribute("stroke-opacity", "0.85");
                if (_hasClass(l, "chain_chain")) {
                    l.setAttribute("stroke-dasharray", "3,3");
                }
            }
        });

        clone.querySelectorAll("circle.bp-wobble-dot").forEach((c) => {
            c.setAttribute("fill", "#7c3aed");
            c.setAttribute("stroke", "#ffffff");
            c.setAttribute("stroke-width", "0.8");
        });

        clone.querySelectorAll("circle.bp-noncanonical-dot").forEach((c) => {
            c.setAttribute("fill", "#ffffff");
            c.setAttribute("stroke", "#64748b");
            c.setAttribute("stroke-width", "1.2");
        });

        clone.querySelectorAll("text.node-label").forEach((t) => {
            const isNumLabel = t.getAttribute("label_type") === "label";
            t.setAttribute("font-family", "Consolas, Tahoma, Arial, sans-serif");
            t.setAttribute("font-weight", "bold");
            t.setAttribute("fill", isNumLabel ? "#334155" : "#0f172a");
        });

        const styleEl = document.createElementNS(SVG_NS, "style");
        styleEl.textContent = [
            "circle.node { stroke: #94a3b8; stroke-width: 1px; opacity: 1; fill: #ffffff; }",
            "circle.node.label { stroke: none; stroke-width: 0; fill: #ffffff; }",
            "polygon.node { stroke: #94a3b8; stroke-width: 1px; opacity: 1; fill: #ffffff; }",
            "path.node { fill: #64748b; stroke: none; }",
            "line.link { stroke: #999999; stroke-opacity: 0.85; stroke-width: 2px; }",
            "line.label_link { stroke: #cbd5e1; stroke-width: 1.2px; stroke-opacity: 0.9; }",
            "line.basepair { stroke: #dc2626; stroke-width: 2px; stroke-opacity: 0.9; }",
            "line.basepair.bp-wobble { stroke: #7c3aed; stroke-width: 2px; stroke-dasharray: 2, 2.5; stroke-opacity: 0.95; }",
            "line.basepair.bp-noncanonical { stroke: #64748b; stroke-width: 1.8px; stroke-dasharray: 2, 2.5; stroke-opacity: 0.9; }",
            "line.pseudoknot { stroke: #ea580c; stroke-width: 2px; stroke-dasharray: 4, 2; stroke-opacity: 0.9; }",
            "line.intermolecule { stroke: #2563eb; stroke-width: 2px; stroke-opacity: 0.9; }",
            "line.chain_chain { stroke-dasharray: 3, 3; }",
            "circle.bp-wobble-dot { fill: #7c3aed; stroke: #ffffff; stroke-width: 0.8px; }",
            "circle.bp-noncanonical-dot { fill: #ffffff; stroke: #64748b; stroke-width: 1.2px; }",
            "text.node-label { font-family: Consolas, Tahoma, Arial, sans-serif; font-weight: bold; fill: #0f172a; }",
            'text.node-label[label_type="label"] { fill: #334155; }',
        ].join("\n");

        const bgRect = document.createElementNS(SVG_NS, "rect");
        bgRect.setAttribute("x", "0");
        bgRect.setAttribute("y", "0");
        bgRect.setAttribute("width", "100%");
        bgRect.setAttribute("height", "100%");
        bgRect.setAttribute("fill", "#ffffff");

        const firstChild = clone.firstChild;
        clone.insertBefore(styleEl, firstChild);
        clone.insertBefore(bgRect, firstChild);

        const serializer = new XMLSerializer();
        return '<?xml version="1.0" encoding="UTF-8"?>\n' + serializer.serializeToString(clone);
    }

    global.NucleoFornac = {
        render: render,
        clear: clear,
        applyColorMode: applyColorMode,
        resize: resize,
        resetView: resetView,
        exportSvg: exportSvg,
        _classifyBasePair: _classifyBasePair,
    };
})(window);
