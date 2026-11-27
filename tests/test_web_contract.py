"""Regression checks for route/template drift in the web interface."""
import re
import unittest
from pathlib import Path
from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]

class WebContractTest(unittest.TestCase):
    def test_template_endpoint_contract(self):
        source = (ROOT / 'supcloud' / 'web.py').read_text(encoding='utf8')
        endpoints = set(re.findall(r'^\s*def ([a-zA-Z_][a-zA-Z_0-9]*)\(', source, re.M))
        endpoints.add('static')
        references = {}
        for template in (ROOT / 'templates').glob('*.html'):
            text = template.read_text(encoding='utf8')
            Environment().parse(text)
            for name in re.findall(r"url_for\(\s*['\"]([a-zA-Z_][a-zA-Z_0-9]*)['\"]", text):
                if name not in endpoints:
                    references.setdefault(str(template.relative_to(ROOT)), set()).add(name)
        self.assertEqual({}, references)

    def test_single_web_module(self):
        self.assertFalse((ROOT / 'supcloud' / 'supcloud').exists())

if __name__ == '__main__':
    unittest.main()
