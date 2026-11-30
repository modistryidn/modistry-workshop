"""Vercel entry point: every /api/* request is routed here (see vercel.json)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server  # noqa: E402

_ready = False


class handler(server.Handler):
    def _handle_api(self, method, path, query):
        global _ready
        if not server.CLOUD:
            raise server.ApiError(500, "DATABASE_URL belum diset di Vercel (Settings → Environment Variables).")
        if not (server.SUPABASE_URL and server.SUPABASE_KEY):
            raise server.ApiError(500, "SUPABASE_URL / SUPABASE_SERVICE_KEY belum diset di Vercel.")
        if not _ready:
            server.init_db()
            server.ensure_bucket()
            _ready = True
        return super()._handle_api(method, path, query)
