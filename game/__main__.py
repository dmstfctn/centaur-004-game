"""python -m game: run the server."""

import logging

import uvicorn


class MaskTokens(logging.Filter):
    """Group links carry a token in ?t=…; keep it out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(a.split("?t=")[0] + "?t=…" if isinstance(a, str) and "?t=" in a else a for a in record.args)
        return True


def main() -> None:
    from .server import cfg
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("uvicorn.access").addFilter(MaskTokens())
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("themefinder").setLevel(logging.WARNING)
    uvicorn.run("game.server:app", host=cfg.host, port=cfg.port, log_level="info")


if __name__ == "__main__":
    main()
