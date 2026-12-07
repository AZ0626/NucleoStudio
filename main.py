# ==============================================================================
# NucleoStudio - main.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - pywebview: BSD-3-Clause License
# - fornac: Apache-2.0 License
# ==============================================================================

import sys


def main():
    if "--legacy-tk" in sys.argv:
        from gui import NucleoStudioGUI
        from utils import resource_path

        app = NucleoStudioGUI()
        try:
            app.iconbitmap(resource_path("icon.ico"))
        except Exception:
            pass
        app.mainloop()
        return

    from webui.server import run_app

    run_app()


if __name__ == "__main__":
    main()
