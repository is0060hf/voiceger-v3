#!/usr/bin/env python3
"""Set up the Voiceger local development environment on macOS (Apple Silicon).

Run with any Python 3.8+ from anywhere:

    python3 scripts/setup_macos.py

What it does (every step is safe to repeat):
  1. creates ./venv with Python 3.10 through uv
  2. installs the pins in requirements-macos.txt, the bundled LangSegment, and pip/wheel/setuptools
  3. links the bundled ./nltk_data into the venv so English TTS finds its tagger data
  4. downloads the model files the app loads into the Hugging Face cache (about 2.4 GB)
  5. links them into the places the code reads and unpacks the G2PW model
  6. checks that every file is in place and that the venv imports PyTorch

Options:
  --recreate      delete ./venv first and build it again
  --skip-models   stop after step 3 (no downloads)
  --root PATH     set up another checkout of this repository instead of the one holding this script

Requirements: macOS, uv (https://docs.astral.sh/uv/) and ffmpeg on PATH.

Nothing tracked by git is modified: ./venv, the model links and the G2PW directory are all ignored.
The model files themselves stay in the Hugging Face cache (~/.cache/huggingface/hub), so removing a
checkout or a worktree does not remove them and the next setup only creates links.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

SCRIPT_REPO = Path(__file__).resolve().parents[1]
REQUIREMENTS = SCRIPT_REPO / "requirements-macos.txt"

# requirements.txt pins contourpy 1.3.2, networkx 3.3 and matplotlib 3.10.3 (need Python >= 3.10)
# together with numba 0.56.4 (needs Python <= 3.10), so 3.10 is the only version that satisfies it.
PYTHON_VERSION = "3.10"

# openai-whisper==20240930 imports pkg_resources in its setup.py, and newer setuptools releases no
# longer ship it. The same bound is installed into the venv for packages that import it at runtime.
SETUPTOOLS_SPEC = "setuptools<81"

G2PW_REPO = "XXXXRT/GPT-SoVITS-Pretrained"

# (Hugging Face repository, pinned revision, files to fetch). Only files the code loads are fetched.
# Revisions are pinned because the checkpoints are unpickled and G2PWModel/config.py is imported by
# the app: a new upstream revision should be reviewed before its hash is put here.
MODEL_REPOS = [
    ("lj1995/GPT-SoVITS", "8f8857563c040d542de108a2c18b0425abd6c9c5", [
        "chinese-hubert-base/*",
        "chinese-roberta-wwm-ext-large/*",
        "gsv-v2final-pretrained/s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
        "gsv-v2final-pretrained/s2G2333k.pth",
    ]),
    ("zunzunpj/zundamon_GPT-SoVITS", "f780c52eca8701f1ce021e9cef44e44c6be7dbc0", [
        "GPT_weights_v2/*",
        "SoVITS_weights_v2/*",
        "README.md",
    ]),
    ("zunzunpj/zundamon_RVC", "66eb673015c157d642689d2e6faa762a2c7e09a5", [
        "zumdaon_rvc_indices_weights/*",
        "README.md",
    ]),
    ("lj1995/VoiceConversionWebUI", "e6d0c1a17da07c33557852f9dfa2bd44cc75737d", [
        "hubert_base.pt",
        "rmvpe.pt",
    ]),
    # The URL in the README (paddlespeech.bj.bcebos.com) answers 404. Upstream GPT-SoVITS install.sh
    # downloads the same archive from this repository.
    (G2PW_REPO, "0c47645e02a7bc3688d7b263b0042c81e3cd82cd", [
        "G2PWModel.zip",
    ]),
]

RVC_INDEX = "train-0814-2_IVF256_Flat_nprobe_1_train-0814-2_v2.index"


class SetupError(Exception):
    """A precondition or a step failed; the message says what to do next."""


def step(number: int, title: str) -> None:
    print(f"\n[{number}/6] {title}", flush=True)


def run(cmd: list[str]) -> None:
    print("  $ " + " ".join(cmd), flush=True)
    done = subprocess.run(cmd)
    if done.returncode != 0:
        raise SetupError(f"command failed with exit code {done.returncode}: {' '.join(cmd)}")


def check_preconditions(root: Path) -> None:
    if platform.system() != "Darwin":
        raise SetupError("this script supports macOS only; on other systems follow README.md")
    if platform.machine() != "arm64":
        print("  warning: only Apple Silicon (arm64) has been verified", flush=True)
    if shutil.which("uv") is None:
        raise SetupError("uv was not found on PATH; install it first (https://docs.astral.sh/uv/)")
    if shutil.which("ffmpeg") is None:
        print("  warning: ffmpeg was not found on PATH; the app needs it to decode audio", flush=True)
    for name in ("voiceger.py", "LangSegment-0.3.5", "nltk_data", "GPT-SoVITS"):
        if not (root / name).exists():
            raise SetupError(f"{root} does not look like this repository: {name} is missing")
    if not REQUIREMENTS.is_file():
        raise SetupError(f"{REQUIREMENTS} is missing")


def place_link(target: Path, link: Path, root: Path) -> None:
    """Point link at target. A correct link or a real file/directory that is already there is kept."""
    shown = os.path.relpath(link, root)
    if not target.exists():
        raise SetupError(f"expected file is missing: {target}")
    if link.is_symlink():
        if os.readlink(link) == str(target):
            print(f"  kept    {shown}")
            return
        link.unlink()
    elif link.exists():
        print(f"  kept    {shown} (already present, not a link)")
        return
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    print(f"  linked  {shown} -> {target}")


def create_venv(root: Path, recreate: bool) -> Path:
    venv = root / "venv"
    python = venv / "bin" / "python"
    if recreate and venv.exists():
        if not (venv / "pyvenv.cfg").is_file():
            raise SetupError(f"{venv} is not a virtual environment; refusing to delete it")
        print(f"  removing {venv}", flush=True)
        shutil.rmtree(venv)
    if python.exists():
        version = subprocess.run([str(python), "--version"], capture_output=True, text=True).stdout.strip()
        if not version.startswith(f"Python {PYTHON_VERSION}."):
            raise SetupError(f"{venv} uses {version or 'an unknown Python'}; rerun with --recreate")
        print(f"  kept    venv ({version})")
        return python
    run(["uv", "python", "install", PYTHON_VERSION])
    run(["uv", "venv", "--python", PYTHON_VERSION, str(venv)])
    return python


def install_dependencies(root: Path, python: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="voiceger_setup_") as work:
        constraints = Path(work) / "build-constraints.txt"
        constraints.write_text(SETUPTOOLS_SPEC + "\n", encoding="utf-8")
        base = ["uv", "pip", "install", "--python", str(python)]
        pinned = base + ["--no-deps", "--build-constraints", str(constraints)]
        run(pinned + ["-r", str(REQUIREMENTS)])
        run(pinned + [str(root / "LangSegment-0.3.5")])
        run(base + ["pip", "wheel", SETUPTOOLS_SPEC])


def fetch_models(python: Path) -> dict[str, Path]:
    """Download through the venv's huggingface_hub and return {repository: snapshot directory}."""
    done = subprocess.run([str(python), str(Path(__file__).resolve()), "--internal-fetch-models"],
                          stdout=subprocess.PIPE, text=True)
    if done.returncode != 0:
        raise SetupError("model download failed; see the messages above and run the script again")
    snapshots = json.loads(done.stdout.strip().splitlines()[-1])
    return {repo: Path(path) for repo, path in snapshots.items()}


def internal_fetch_models() -> int:
    """Runs inside the venv. Prints one JSON line on stdout; progress goes to stderr."""
    from huggingface_hub import snapshot_download

    snapshots = {}
    for repo, revision, patterns in MODEL_REPOS:
        print(f"  fetching {repo}@{revision[:8]}", file=sys.stderr, flush=True)
        snapshots[repo] = snapshot_download(repo_id=repo, revision=revision, allow_patterns=patterns)
    print(json.dumps(snapshots))
    return 0


def model_links(root: Path, snap: dict[str, Path]) -> list[tuple[Path, Path]]:
    gsv = root / "GPT-SoVITS"
    pretrained = gsv / "GPT_SoVITS" / "pretrained_models"
    assets = gsv / "Retrieval-based-Voice-Conversion-WebUI" / "assets"
    base = snap["lj1995/GPT-SoVITS"]
    rvc_base = snap["lj1995/VoiceConversionWebUI"]
    rvc_voice = snap["zunzunpj/zundamon_RVC"] / "zumdaon_rvc_indices_weights"
    return [
        (base / "chinese-hubert-base", pretrained / "chinese-hubert-base"),
        (base / "chinese-roberta-wwm-ext-large", pretrained / "chinese-roberta-wwm-ext-large"),
        (base / "gsv-v2final-pretrained", pretrained / "gsv-v2final-pretrained"),
        (snap["zunzunpj/zundamon_GPT-SoVITS"], gsv / "zundamon_GPT-SoVITS"),
        (rvc_base / "hubert_base.pt", assets / "hubert" / "hubert_base.pt"),
        (rvc_base / "rmvpe.pt", assets / "rmvpe" / "rmvpe.pt"),
        (rvc_voice / "train-0814-2.pth", assets / "weights" / "train-0814-2.pth"),
        (rvc_voice / RVC_INDEX, assets / "indices" / RVC_INDEX),
    ]


def place_g2pw(root: Path, snap: dict[str, Path]) -> None:
    """Unpack G2PWModel.zip into GPT_SoVITS/text/G2PWModel (the app tries a dead URL when it is absent)."""
    destination = root / "GPT-SoVITS" / "GPT_SoVITS" / "text" / "G2PWModel"
    shown = os.path.relpath(destination, root)
    if destination.is_dir():
        print(f"  kept    {shown}")
        return
    archive = snap[G2PW_REPO] / "G2PWModel.zip"
    with tempfile.TemporaryDirectory(prefix="voiceger_g2pw_") as work:
        with zipfile.ZipFile(archive) as bundle:
            unsafe = [n for n in bundle.namelist() if n.startswith("/") or ".." in n.split("/")]
            if unsafe:
                raise SetupError(f"{archive} has entries outside its own directory: {unsafe[:3]}")
            bundle.extractall(work)
        extracted = Path(work) / "G2PWModel"
        if not extracted.is_dir():
            raise SetupError(f"{archive} does not contain a G2PWModel directory")
        shutil.move(str(extracted), str(destination))
    print(f"  placed  {shown}")


def required_files(root: Path) -> list[Path]:
    gsv = root / "GPT-SoVITS"
    pretrained = gsv / "GPT_SoVITS" / "pretrained_models"
    assets = gsv / "Retrieval-based-Voice-Conversion-WebUI" / "assets"
    voice = gsv / "zundamon_GPT-SoVITS"
    return [
        pretrained / "chinese-hubert-base" / "pytorch_model.bin",
        pretrained / "chinese-roberta-wwm-ext-large" / "pytorch_model.bin",
        pretrained / "gsv-v2final-pretrained" / "s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
        pretrained / "gsv-v2final-pretrained" / "s2G2333k.pth",
        voice / "GPT_weights_v2" / "zudamon_style_1-e15.ckpt",
        voice / "SoVITS_weights_v2" / "zudamon_style_1_e8_s96.pth",
        gsv / "GPT_SoVITS" / "text" / "G2PWModel" / "g2pW.onnx",
        assets / "hubert" / "hubert_base.pt",
        assets / "rmvpe" / "rmvpe.pt",
        assets / "weights" / "train-0814-2.pth",
        assets / "indices" / RVC_INDEX,
    ]


def verify(root: Path, python: Path, with_models: bool) -> None:
    probe = "import torch, streamlit; print('  torch', torch.__version__, '/ mps', torch.backends.mps.is_available())"
    run([str(python), "-c", probe])
    if not (root / "venv" / "nltk_data" / "taggers").is_dir():
        raise SetupError("venv/nltk_data does not reach the bundled NLTK data")
    if not with_models:
        return
    missing = [p for p in required_files(root) if not p.is_file()]
    for path in missing:
        print(f"  MISSING {os.path.relpath(path, root)}")
    if missing:
        raise SetupError(f"{len(missing)} model file(s) are missing")
    print(f"  all {len(required_files(root))} model files are in place")


def main() -> int:
    parser = argparse.ArgumentParser(description="Set up the Voiceger development environment on macOS.")
    parser.add_argument("--recreate", action="store_true", help="delete ./venv first and build it again")
    parser.add_argument("--skip-models", action="store_true", help="do not download or link model files")
    parser.add_argument("--root", type=Path, default=SCRIPT_REPO, help="checkout to set up (default: this one)")
    parser.add_argument("--internal-fetch-models", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.internal_fetch_models:
        return internal_fetch_models()

    root = args.root.resolve()
    try:
        print(f"Setting up {root}")
        check_preconditions(root)
        step(1, f"Virtual environment (Python {PYTHON_VERSION})")
        python = create_venv(root, args.recreate)
        step(2, "Dependencies")
        install_dependencies(root, python)
        step(3, "NLTK data")
        place_link(root / "nltk_data", root / "venv" / "nltk_data", root)
        if args.skip_models:
            print("\n[4/6] and [5/6] skipped (--skip-models)")
        else:
            step(4, "Model download (Hugging Face cache)")
            snapshots = fetch_models(python)
            step(5, "Model placement")
            for target, link in model_links(root, snapshots):
                place_link(target, link, root)
            place_g2pw(root, snapshots)
        step(6, "Checks")
        verify(root, python, with_models=not args.skip_models)
    except SetupError as error:
        print(f"\nSetup stopped: {error}", file=sys.stderr)
        return 1
    print("\nDone. Start the app with:")
    print(f"  cd {root} && venv/bin/python voiceger.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
