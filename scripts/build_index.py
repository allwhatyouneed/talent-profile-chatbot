from __future__ import annotations

from app.config import get_settings
from app.ingest import build_index


def main() -> None:
    s = get_settings()
    print(f"Reading CVs from   : {s.cv_dir}")
    print(f"Reading notes from : {s.notes_dir}")
    n = build_index(s, reset=True)
    if n == 0:
        print(
            "\n⚠️  No content indexed. Add your CV PDF to data/cv/ and/or notes to "
            "data/notes/ and run again."
        )
    else:
        print(f"\n✅ Indexed {n} chunks into {s.chroma_dir}")


if __name__ == "__main__":
    main()
