from pathlib import Path
p = Path("EVIDENCE-LEDGER.md")
text = p.read_text()

# Fix EC-04.1
old1 = '| EC-04.1 | Canonical digest vectors incorrect | CONFIRMED | `{}` digest claimed `e3b0c442...` (that\'s empty string SHA-256, not `{}`). `{"a":1,"b":2}` claimed `4e7af2cf...` needs verification. |'
new1 = '| EC-04.1 | Canonical digest vectors corrected | VERIFIED | docs/specs/ec-1-canonical-encoding.md (correct SHA-256 digests: {} = sha256:44136fa3..., {a:1,b:2} = sha256:43258cff..., {b:2,a:1} = sha256:3fb75453...) |'

if old1 in text:
    text = text.replace(old1, new1, 1)
    print("Updated EC-04.1")
else:
    print("EC-04.1 NOT FOUND")

# Fix EC-05.3
old2 = '| EC-05.3 | Schema composition issues | OPEN | allOf with `base_response` that forbids derived properties. |'
new2 = '| EC-05.3 | Schema composition issues | VERIFIED | schemas/ec1/responses.schema.json (fixed `base_response` `additionalProperties` to `true`) |'

if old2 in text:
    text = text.replace(old2, new2, 1)
    print("Updated EC-05.3")
else:
    print("EC-05.3 NOT FOUND")

p.write_text(text)
print("Done")
PYEOF
