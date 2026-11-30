import logging
import json
from datetime import datetime, timezone

class JsonFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps({"wall_utc":datetime.fromtimestamp(record.created,timezone.utc).isoformat(),"level":record.levelname,"logger":record.name,"message":record.getMessage()},ensure_ascii=False)

def make_logger(name,stream=None):
    """App owns logger setup; no mutation of root logger or global handlers."""
    logger=logging.Logger(name)
    handler=logging.StreamHandler(stream);handler.setFormatter(JsonFormatter())
    logger.addHandler(handler);logger.setLevel(logging.INFO);logger.propagate=False
    return logger
