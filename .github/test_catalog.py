import unittest
from unittest.mock import patch
import catalog


def file(name, size=12):
    return dict(type="blob", path=name, mode="100644", size=size, sha=name + str(size))


def folder(name, sha):
    return dict(type="tree", path=name, mode="040000", sha=sha)


class CatalogTest(unittest.TestCase):
    def test_refresh(self):
        data = {None: {}, "old": {"gone.png": file("gone.png")},
                "new": {"night": folder("night", "nested")},
                "nested": {"a #1.JPG": file("a #1.JPG"), "file.txt": file("file.txt")},
                "upload": {"sun.webp": file("sun.webp")}}
        root = {"Trips": folder("Trips", "new"), "2027": folder("2027", "upload"),
                ".github": folder(".github", "ignored"), "home.png": file("home.png"),
                "link.png": dict(file("link.png"), mode="120000")}
        old = {"folders": [{"path": "Trips", "sha": "old"}], "chosen": [["Trips/gone.png", 2, "Gone"]]}
        with patch.object(catalog, "tree", side_effect=data.__getitem__):
            new = catalog.build(root, old, old["chosen"])
            self.assertEqual([f["path"] for f in new["folders"]], ["Trips", "2027"])
            self.assertEqual([f[0] for f in new["chosen"]], ["home.png", "Trips/night/a #1.JPG", "2027/sun.webp"])
            self.assertEqual(new, catalog.build(root, new, []))
            self.assertEqual(catalog.build({}, new, []), {"folders": [], "chosen": []})

    def test_escaping(self):
        marker = "<!-- collections:start -->\n<!-- collections:end -->"
        html = catalog.render(marker, {"folders": [{"path": "[x] | <tag>"}]}, {})
        self.assertIn("%5Bx%5D%20%7C%20%3Ctag%3E", html)
        self.assertNotIn("<tag>", html)
