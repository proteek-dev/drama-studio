"""Rebuilds the library part of studio/prerequisites.json from requirements/mac.txt and requirements/windows.txt.

Only needed after changing a version. The setup screen downloads exactly the files listed there, one at a time,
and checks each one's size and SHA-256 fingerprint before using it.

    python tools/make_prerequisites.py
"""
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIST = ROOT / "studio" / "prerequisites.json"
FITS = {"mac": re.compile(r"macosx_(\d+)_\d+_(arm64|universal2)$|^any$"), "windows": re.compile(r"win_amd64$|^any$")}


def get(url, method="GET"):
    return urllib.request.urlopen(urllib.request.Request(url, method=method, headers={"User-Agent": "DramaStudio"}), timeout=60)


def fits(file, system):
    """Could this wheel run on Python 3.13 on that system?"""
    python, abi, platform = file[:-4].split("-")[-3:]
    ok = "cp313" in python.split(".") and abi in ("cp313", "abi3", "none") or "py3" in python.split(".") or abi == "abi3" and re.match(r"cp3(\d+)$", python) and int(python[3:]) <= 13
    return bool(ok) and any(FITS[system].search(p) for p in platform.split("."))


def torch_files(name, version, system):
    build = version.split("+")[1]
    page = get(f"https://download.pytorch.org/whl/{build}/{name}/").read().decode()
    for url, sha in re.findall(r'href="([^"#]+\.whl)#sha256=([0-9a-f]{64})"', page):
        file = url.rsplit("/", 1)[1].replace("%2B", "+")
        if file.startswith(f"{name}-{version}-") and fits(file, system):
            yield file, url, int(get(url, "HEAD").headers["Content-Length"]), sha


def pypi_files(name, version):
    for u in json.load(get(f"https://pypi.org/pypi/{name}/{version}/json"))["urls"]:
        if u["packagetype"] == "bdist_wheel":
            yield u["filename"], u["url"], u["size"], u["digests"]["sha256"]


def libraries(system):
    text = (ROOT / "requirements" / f"{system}.txt").read_text(encoding="utf-8")

    def one(row):
        name, version, rest = row
        files = torch_files(name, version, system) if "+" in version else pypi_files(name, version)
        found = [{"file": f, "url": u, "size": n, "sha256": h} for f, u, n, h in files if fits(f, system) and h in rest]
        if not found:
            raise SystemExit(f"{name} {version} has no ready-made file for {system}")
        return {"name": name, "version": version, "files": found}

    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(one, re.findall(r"^([A-Za-z0-9_.-]+)==([^\s\\;]+)([^\n]*(?:\n    [^\n]*)*)", text, re.M)))


if __name__ == "__main__":
    data = json.loads(LIST.read_text(encoding="utf-8"))
    data["libraries"] = {s: libraries(s) for s in FITS}
    LIST.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    for s, libs in data["libraries"].items():
        print(f"{s}: {len(libs)} libraries, about {sum(max(f['size'] for f in x['files']) for x in libs) / 1e9:.2f} GB")
