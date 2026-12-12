"""Import helper: scripts/ is not a package."""
import importlib.util
import os

_p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "migrate_sqlite_to_postgres.py")
_spec = importlib.util.spec_from_file_location("migrate_sqlite_to_postgres", _p)
migrate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migrate)
