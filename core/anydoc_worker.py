"""Convert one Office/markup document locally in a killable child process."""
import sys


def main() -> int:
    try:
        import anydoc
    except ImportError as ex:
        sys.stderr.buffer.write(f"anydoc import failed: {ex}\n".encode("utf-8", errors="replace"))
        return 2
    try:
        # ISO 32000 permits the header within the first 1024 bytes. Keep renamed
        # PDFs out of anydoc so they cannot bypass the established pypdf lane.
        with open(sys.argv[1], "rb") as fh:
            if b"%PDF-" in fh.read(1024):
                raise ValueError("PDF signature rejected by the non-PDF document worker")
        text = anydoc.to_markdown(sys.argv[1], ocr="reject")
        encoded = text.encode("utf-8")
    except OSError as ex:
        sys.stderr.buffer.write(
            f"{type(ex).__name__}: {ex}\n".encode("utf-8", errors="replace"))
        return 3
    except Exception as ex:
        sys.stderr.buffer.write(
            f"{type(ex).__name__}: {ex}\n".encode("utf-8", errors="replace"))
        return 1
    sys.stdout.buffer.write(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
