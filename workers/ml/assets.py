"""Install the official, checksum-verified base checkpoints."""

import hashlib
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile

from shared.store import artifact


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url, path, digest):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and sha(path) == digest:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as partial:
        temp = Path(partial.name)
    try:
        subprocess.run(
            ["curl", "--fail", "--location", "--retry", "3", "--output", str(temp), url], check=True
        )
        if sha(temp) != digest:
            raise ValueError(f"Checkpoint checksum mismatch for {path.name}")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def main():
    yolo = "https://github.com/ultralytics/assets/releases/download/v8.4.0/"
    for name, digest in (
        ("yolo26n.pt", "9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef"),
        ("yolo26s.pt", "646f8bc3fe0a656803d95c294f7852321748cb29d13466a1af8862e2db384a1b"),
    ):
        download(yolo + name, artifact(f"models/{name}"), digest)
    download(
        "https://huggingface.co/facebook/sam2.1-hiera-tiny/resolve/main/sam2.1_hiera_tiny.pt",
        artifact("models/sam2.1_hiera_tiny.pt"),
        "7402e0d864fa82708a20fbd15bc84245c2f26dff0eb43a4b5b93452deb34be69",
    )


if __name__ == "__main__":
    main()
