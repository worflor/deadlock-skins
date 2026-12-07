"""Supply editorial release notes to the pinned source renderer before it derives history, pages and feeds."""
import importlib.util
import sys


def main():
    renderer = sys.argv.pop(1)
    spec = importlib.util.spec_from_file_location("pinned_store_source", renderer)
    source = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(source)
    read_bundle = source.read_bundle

    def read_with_notes(entry, base, taxonomy):
        bundle = read_bundle(entry, base, taxonomy)
        if "release_notes" in entry:
            version = bundle["spec"]["release"]
            bundle["changelog"] = f"## {version}\n\n{entry['release_notes']}\n"
        return bundle

    source.read_bundle = read_with_notes
    source.main()


if __name__ == "__main__":
    main()
