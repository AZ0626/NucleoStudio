# ==============================================================================
# NucleoStudio - report/generator.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

import dataclasses
import json
import os
from string import Template

from core.models import VisualizationData


class HtmlReportGenerator:
    """HTMLレポートを生成するクラス"""

    _template_cache: str | None = None

    @classmethod
    def _load_template(cls) -> str:
        """HTMLテンプレートファイルを読み込む（キャッシュ付き）"""
        if cls._template_cache is None:
            template_path = os.path.join(
                os.path.dirname(__file__), "template.html"
            )
            with open(template_path, "r", encoding="utf-8") as f:
                cls._template_cache = f.read()
        return cls._template_cache

    @staticmethod
    def generate(data: VisualizationData, output_path: str):
        """VisualizationData からHTMLレポートを生成してファイルに出力する"""
        html = Template(HtmlReportGenerator._load_template())
        html_content = html.safe_substitute(
            template=json.dumps(data.template_seq),
            amplicon=json.dumps(data.amplicon_seq),
            fwd_primer=json.dumps(data.fwd_primer),
            rev_primer=json.dumps(data.rev_primer),
            fwd_hybrid=json.dumps(data.fwd_hybrid),
            rev_hybrid=json.dumps(data.rev_hybrid),
            fwd_ns_sense=json.dumps(data.fwd_ns_sense),
            fwd_ns_anti=json.dumps(data.fwd_ns_anti),
            rev_ns_sense=json.dumps(data.rev_ns_sense),
            rev_ns_anti=json.dumps(data.rev_ns_anti),
            fwd_ns_amplicon_sense=json.dumps(data.fwd_ns_amplicon_sense),
            fwd_ns_amplicon_anti=json.dumps(data.fwd_ns_amplicon_anti),
            rev_ns_amplicon_sense=json.dumps(data.rev_ns_amplicon_sense),
            rev_ns_amplicon_anti=json.dumps(data.rev_ns_amplicon_anti),
            thermo_warnings=json.dumps(
                [dataclasses.asdict(w) for w in data.thermo_warnings]
            ),
        )

        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html_content)
