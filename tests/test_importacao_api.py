# -*- coding: utf-8 -*-
"""O processo CGI de uma consulta não carrega o que só o painel usa."""
import os
import subprocess
import sys
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestImportacaoDaApi(unittest.TestCase):
    def test_api_nao_importa_coletores_fora_das_rotas_de_status(self):
        programa = (
            "import sys\n"
            "import web.nucleo\n"
            "pesados = sorted(m for m in sys.modules if m == 'core.painel_status'\n"
            "                 or m.split('.')[0] == 'coletor' or m == 'urllib.request')\n"
            "print(','.join(pesados))\n")
        saida = subprocess.run([sys.executable, "-c", programa], cwd=ROOT, env=dict(os.environ),
                               capture_output=True, text=True, timeout=120)
        self.assertEqual(saida.returncode, 0, saida.stderr)
        self.assertEqual(saida.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
