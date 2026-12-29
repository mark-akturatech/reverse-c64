"""Query the published knowledge base in kb/: addresses, topics, snippets, free text.

The JSON files in kb/ are the truth; kb/.build/kb.sqlite is a derived cache with a full-text
index, rebuilt whenever a KB file is newer than it. The layout is read from kb/index.json, so
no space, region or path is hardcoded here.
"""

from rc64.kb.store import KB, AmbiguousTopic, KBError, parse_address

__all__ = ["KB", "AmbiguousTopic", "KBError", "parse_address"]
