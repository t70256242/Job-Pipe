"""docgen: standalone resume and cover-letter generators.

Pure standard library, no dependency on the rest of jobpipe. Copy this folder
anywhere and use it on its own:

    python -m docgen.resume --help
    python -m docgen.letter --help

or import it:

    from docgen import resume, letter
"""

__version__ = "1.0.0"

__all__ = ["letter", "resume", "__version__"]


def __getattr__(name):
    """Import submodules lazily so `python -m docgen.resume` runs warning-free."""
    if name in ("letter", "resume"):
        import importlib

        return importlib.import_module("." + name, __name__)
    raise AttributeError(name)
