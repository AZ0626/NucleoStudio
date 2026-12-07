/* ============================================================================
 * NucleoStudio - webui/primer_map.js
 * 鋳型DNA・PCR産物上の特異的／非特異的結合 Overview Map および配列ハイライト描画
 * ============================================================================ */
(function (global) {
    "use strict";

    function getReverseComplement(seq) {
        const compl = { A: "T", T: "A", G: "C", C: "G", N: "N" };
        return seq
            .split("")
            .reverse()
            .map((c) => compl[c] || c)
            .join("");
    }

    function findMatches(template, binderSeq, bindsToSense) {
        if (!template || !binderSeq) return [];
        const searchSeq = bindsToSense ? getReverseComplement(binderSeq) : binderSeq;
        const indices = [];
        let pos = template.indexOf(searchSeq);
        while (pos !== -1) {
            indices.push({ start: pos, end: pos + searchSeq.length, seq: searchSeq });
            pos = template.indexOf(searchSeq, pos + 1);
        }
        return indices;
    }

    function buildHits(visData) {
        const templateStr = (visData.template_seq || "").trim().toUpperCase();
        const ampliconStr = (visData.amplicon_seq || "").trim().toUpperCase();
        const hits = [];
        const ampliconHits = [];

        if (!templateStr) {
            return { templateStr, ampliconStr, hits, ampliconHits };
        }

        const addPrimer = (seq, bindsTo, type, isAmplicon) => {
            if (!seq) return;
            const targetSeq = isAmplicon ? ampliconStr : templateStr;
            if (!targetSeq) return;
            const matches = findMatches(targetSeq, seq.toUpperCase(), bindsTo === "sense");
            matches.forEach((m) => {
                const entry = { ...m, type, bindsTo, binderSeq: seq };
                if (isAmplicon) ampliconHits.push(entry);
                else hits.push(entry);
            });
        };

        const addNS = (items, bindsTo, typeBase, isAmplicon) => {
            if (!Array.isArray(items)) return;
            items.forEach((item) => {
                const entry = {
                    start: item.match_range[0],
                    end: item.match_range[1],
                    seq: item.seq,
                    type: typeBase + "-" + item.offset,
                    bindsTo: bindsTo,
                    binderSeq: item.seq,
                    offset: item.offset,
                };
                if (isAmplicon) ampliconHits.push(entry);
                else hits.push(entry);
            });
        };

        addPrimer(visData.fwd_hybrid, "anti", "fwd-spec", false);
        addPrimer(visData.rev_hybrid, "sense", "rev-spec", false);
        addNS(visData.fwd_ns_sense, "sense", "fwd-ns-sense", false);
        addNS(visData.fwd_ns_anti, "anti", "fwd-ns-anti", false);
        addNS(visData.rev_ns_sense, "sense", "rev-ns-sense", false);
        addNS(visData.rev_ns_anti, "anti", "rev-ns-anti", false);

        if (ampliconStr) {
            addPrimer(visData.fwd_primer, "anti", "fwd-spec", true);
            addPrimer(visData.rev_primer, "sense", "rev-spec", true);
            addNS(visData.fwd_ns_amplicon_sense, "sense", "fwd-ns-sense", true);
            addNS(visData.fwd_ns_amplicon_anti, "anti", "fwd-ns-anti", true);
            addNS(visData.rev_ns_amplicon_sense, "sense", "rev-ns-sense", true);
            addNS(visData.rev_ns_amplicon_anti, "anti", "rev-ns-anti", true);
        }

        return { templateStr, ampliconStr, hits, ampliconHits };
    }

    function renderMap(canvas, len, hits) {
        if (!canvas) return;
        const containerW = canvas.parentElement ? canvas.parentElement.clientWidth : 0;
        const w = Math.max(480, containerW ? containerW - 16 : 860);
        const h = 150;
        canvas.width = w;
        canvas.height = h;

        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, w, h);
        const pad = 26;
        const drawW = w - pad * 2;
        if (len === 0) return;
        const scale = drawW / len;
        const midY = h / 2 + 4;

        ctx.beginPath();
        ctx.moveTo(pad, midY);
        ctx.lineTo(pad + drawW, midY);
        ctx.strokeStyle = "#94a3b8";
        ctx.lineWidth = 2;
        ctx.stroke();

        ctx.font = "12px Consolas, monospace";
        ctx.fillStyle = "#475569";
        ctx.fillText("5'", pad - 18, midY + 4);
        ctx.fillText("3'", pad + drawW + 6, midY + 4);

        const sortedHits = [...hits].sort((a, b) => {
            const aSpec = a.type.endsWith("-spec") ? 0 : 1;
            const bSpec = b.type.endsWith("-spec") ? 0 : 1;
            return aSpec - bSpec;
        });

        sortedHits.forEach((hit) => {
            const x = pad + hit.start * scale;
            const width = Math.max(3, (hit.end - hit.start) * scale);
            let color = "#000";

            if (hit.type === "fwd-spec") color = "#ff6f00";
            else if (hit.type === "rev-spec") color = "#0055ff";
            else if (hit.type.startsWith("fwd-ns")) {
                if (hit.type.endsWith("-0")) color = "#ff6f00";
                else if (hit.type.endsWith("-1")) color = "#ff926e";
                else color = "#ffd7ce";
            } else if (hit.type.startsWith("rev-ns")) {
                if (hit.type.endsWith("-0")) color = "#0055ff";
                else if (hit.type.endsWith("-1")) color = "#7288ff";
                else color = "#b4bdff";
            }

            const isSpec = hit.type === "fwd-spec" || hit.type === "rev-spec";
            const symbol = hit.bindsTo === "anti" ? (isSpec ? "▶" : "▷") : (isSpec ? "◀" : "◁");

            ctx.fillStyle = color;
            if (!isSpec) {
                if (hit.type.endsWith("-0")) ctx.globalAlpha = 0.85;
                else if (hit.type.endsWith("-1")) ctx.globalAlpha = 0.65;
                else ctx.globalAlpha = 0.45;
            } else {
                ctx.globalAlpha = 1.0;
            }

            ctx.fillRect(x, midY - 10, width, 20);
            ctx.globalAlpha = 1.0;
            ctx.fillStyle = color;
            ctx.font = "bold 13px Arial";
            ctx.textAlign = "center";
            ctx.textBaseline = "bottom";
            ctx.fillText(symbol, x + width / 2, midY - 12);
        });
    }

    function renderSequence(container, seq, hits) {
        if (!container) return;
        container.innerHTML = "";
        if (!seq) {
            container.textContent = "配列データがありません。";
            return;
        }

        const chars = seq.split("").map((c) => ({ char: c, types: new Set() }));
        const getPriority = (type) => {
            if (type === "fwd-spec" || type === "rev-spec") return 100;
            if (type.endsWith("-0")) return 50;
            if (type.endsWith("-1")) return 40;
            if (type.endsWith("-2")) return 30;
            return 0;
        };

        hits.forEach((hit) => {
            for (let i = hit.start; i < hit.end; i++) {
                if (chars[i]) chars[i].types.add(hit.type);
            }
        });

        const fragment = document.createDocumentFragment();
        chars.forEach((c) => {
            const span = document.createElement("span");
            span.textContent = c.char;
            span.className = "seq-char";

            if (c.types.size > 0) {
                let bestSpec = null;
                let bestNS = null;
                c.types.forEach((t) => {
                    if (t.endsWith("-spec")) {
                        if (!bestSpec || getPriority(t) > getPriority(bestSpec)) bestSpec = t;
                    } else {
                        if (!bestNS || getPriority(t) > getPriority(bestNS)) bestNS = t;
                    }
                });
                if (bestSpec) span.classList.add("hl-" + bestSpec);
                if (bestNS) span.classList.add("hl-" + bestNS);
            }
            fragment.appendChild(span);
        });
        container.appendChild(fragment);
    }

    function renderAll(visData, mapCanvas, templateBox, ampliconBox) {
        if (!visData || !visData.template_seq) {
            if (mapCanvas) {
                const ctx = mapCanvas.getContext("2d");
                ctx.clearRect(0, 0, mapCanvas.width, mapCanvas.height);
            }
            if (templateBox) templateBox.textContent = "チェックを実行すると表示されます。";
            if (ampliconBox) ampliconBox.textContent = "チェックを実行すると表示されます。";
            return;
        }
        const parsed = buildHits(visData);
        renderMap(mapCanvas, parsed.templateStr.length, parsed.hits);
        renderSequence(templateBox, parsed.templateStr, parsed.hits);
        if (parsed.ampliconStr) {
            renderSequence(ampliconBox, parsed.ampliconStr, parsed.ampliconHits);
        } else if (ampliconBox) {
            ampliconBox.textContent = "PCR産物 (Amplicon) は生成されませんでした。";
        }
    }

    global.NucleoPrimerMap = {
        renderAll: renderAll,
        renderMap: renderMap,
    };
})(window);
