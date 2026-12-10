"""Generate the registry's JSON Schema from its LinkML source.

Runs in an isolated LinkML environment (`just schema`, `just schema-check`);
nothing else in this repository imports LinkML. Validation at runtime and in
clauz3 core uses only the committed JSON Schema.
"""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from linkml.generators.jsonschemagen import JsonSchemaGenerator

root = Path(__file__).resolve().parents[1]
source = root / "schema/registry.linkml.yaml"
destination = root / "src/clauz3_registry/registry.schema.json"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--check", action="store_true", help="fail if the JSON Schema is stale")
args = parser.parse_args()
data = json.loads(JsonSchemaGenerator(str(source), top_class="Registry").serialize())
data["$comment"] = "Generated from schema/registry.linkml.yaml, SHA256 " + (
    sha256(source.read_bytes()).hexdigest()
)
rendered = json.dumps(data, indent=2, sort_keys=True) + "\n"
if args.check:
    if destination.read_text() != rendered:
        raise SystemExit("registry.schema.json is stale; run `just schema`")
else:
    destination.write_text(rendered)
