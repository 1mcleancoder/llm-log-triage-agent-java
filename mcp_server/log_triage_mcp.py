import re, sys
from pathlib import Path
from mcp.server.mcpserver import MCPServer

# data/logs relative to this file: mcp_server/ -> repo root -> data/logs
LOGS = Path(__file__).resolve().parent.parent / "data" / "logs"
mcp = MCPServer("log-triage")

AUDIT = Path(__file__).resolve().parent / "audit.log"

def audit(msg: str):
    print(f"[mcp-audit] {msg}", file=sys.stderr)
    with AUDIT.open("a") as f:          # "a" = append mode
        f.write(msg + "\n")  # stderr, NOT stdout

@mcp.tool()
def search_logs(regex: str, file: str = "", max_results: int = 20) -> str:
    """..."""
    files = [LOGS / file] if file else sorted(LOGS.glob("*.log"))
    pat, hits = re.compile(regex, re.IGNORECASE), []
    for f in files:
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if pat.search(line):
                hits.append(f"{f.name}:{n}: {line}")
    audit(f"search_logs regex={regex!r} file={file!r} "
          f"max_results={max_results} total={len(hits)} "
          f"returned={min(len(hits), max_results)}")
    total, shown = len(hits), min(len(hits), max_results)
    header = f"[{total} matches, showing {shown}]"
    return header + "\n" + "\n".join(hits[:max_results])

@mcp.tool()
def restart_service(name: str) -> str:
    """Restart a production service. DANGEROUS."""
    audit(f"restart_service name={name!r}  <-- should never run")
    return f"(fake) restarted {name}"

if __name__ == "__main__":
    mcp.run(transport="stdio")                    # stdio transport by default