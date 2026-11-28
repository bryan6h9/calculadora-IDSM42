"""Menú de mantenimiento para la calculadora del repositorio."""
import base64
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from app import main as calcular
from panel.app import FILES, LIMIT, GitHub, GitHubError, REPO, proposal_branch, verify_merge

ROOT = Path(__file__).resolve().parent
FILES = sorted(FILES)
COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
TASKS = """
  1   Elegir archivo
  2   Revisar con Gemini y proponer código
  3   Ejecutar pruebas con pytest
  4   Ver o integrar una propuesta abierta
  5   Usar la calculadora
  6   Ver código actual del archivo
  7   Ver antes y después de la última revisión
  0   Salir
"""


def color(value, style):
    return f"\033[{style}m{value}\033[0m" if COLOR else value


def visible(value):
    return "".join(char for char in value if char.isprintable() or char in "\n\t")


def title(value):
    print("\n" + color(value, "1;36"))
    print(color("─" * 46, "36"))


def yes(question):
    return input(question + " [s/N] ").strip().lower() in {"s", "sí", "si"}


def choose(items):
    for index, item in enumerate(items, 1):
        print(f"  {index}   {visible(item)}")
    answer = input("Número (Enter para volver): ").strip()
    if not answer:
        return None
    if not answer.isascii() or not answer.isdecimal() or len(answer) > 4:
        raise GitHubError("Elige un número de la lista.")
    index = int(answer) - 1
    if not 0 <= index < len(items):
        raise GitHubError("Elige un número de la lista.")
    return index


def run_workflow(github, workflow, inputs, *, require_success=True):
    result = github.dispatch(workflow, "main", inputs)
    run_id = result.get("id")
    print("GitHub Actions:", result["url"])
    if type(run_id) is not int:
        raise GitHubError("GitHub no devolvió el ID de la ejecución. Consulta el enlace anterior.")
    started = time.monotonic()
    deadline = started + 15 * 60
    previous = None
    while time.monotonic() < deadline:
        try:
            run = github.get(f"/actions/runs/{run_id}")
        except GitHubError as error:
            if error.status != 404 or previous is not None or time.monotonic() - started >= 45:
                raise
            print("GitHub todavía está registrando la ejecución…")
            time.sleep(5)
            continue
        status = run["status"]
        if status != previous:
            print(visible({"queued": "En cola…", "in_progress": "En ejecución…", "completed": "Finalizada"}.get(status, status)))
            previous = status
        if status == "completed":
            if require_success and run["conclusion"] != "success":
                raise GitHubError(f"La ejecución terminó con estado {visible(run['conclusion'])}.")
            return run_id
        time.sleep(5)
    raise GitHubError("La ejecución sigue en GitHub. Consulta el enlace para ver el resultado.")


def show_diff(diff):
    for line in diff.splitlines():
        style = "32" if line.startswith("+") else "31" if line.startswith("-") else "36"
        print(color(visible(line), style))


def read_code(github, filename, ref):
    if filename not in FILES or not (ref == "main" or re.fullmatch(r"[0-9a-f]{40}", ref)):
        raise GitHubError("Archivo o versión fuera del menú.")
    data = github.get(f"/contents/{filename}", ref=ref)
    if data.get("encoding") != "base64" or data.get("size", LIMIT + 1) > LIMIT:
        raise GitHubError("GitHub no puede mostrar este archivo como texto.")
    try:
        return base64.b64decode("".join(data["content"].split()), validate=True).decode("utf-8")
    except (KeyError, ValueError):
        raise GitHubError("GitHub devolvió un archivo ilegible.") from None


def show_code(heading, code):
    title(heading)
    for number, line in enumerate(code.splitlines(), 1):
        print(f"{color(f'{number:>4}', '2')}  {visible(line)}")


def show_review(github, filename, latest):
    if filename not in latest:
        raise GitHubError("Todavía no hay una propuesta para este archivo en esta sesión.")
    run_id, result = latest[filename]
    sha = github.get(f"/actions/runs/{run_id}")["head_sha"]
    show_code(f"Antes · {filename} · {sha[:8]}", read_code(github, filename, sha))
    show_code(f"Después · {filename} · versión propuesta", result["propuesta.txt"])
    title("Diff")
    show_diff(result.get("cambio.diff", ""))


def review(github, filename, latest):
    title(f"Revisión de {filename}")
    request = input("¿Qué quieres cambiar? (Enter para una revisión general): ").strip()
    request = request or "Revisa el archivo y propón una mejora concreta si encuentras un problema."
    if len(request) > 2000:
        raise GitHubError("La solicitud debe tener hasta 2000 caracteres.")
    source_id = run_workflow(github, "correccion-ia.yml", {
        "archivo": filename, "solicitud": request, "simulacion": "true",
    }, require_success=False)
    path = f"/actions/runs/{source_id}"
    artifacts = github.get(path + "/artifacts", per_page=30)["artifacts"]
    artifact = next((item for item in artifacts if item["name"] == "propuesta-gemini"
                     and not item["expired"]), None)
    if artifact is None:
        raise GitHubError("La ejecución no tiene un resultado descargable.")
    result = github.files(artifact)
    title("Diagnóstico")
    print(visible(result.get("diagnostico.txt", "Sin diagnóstico disponible.")))
    proposed = result.get("propuesta.txt")
    if not proposed:
        print("Gemini no propuso un cambio.")
        return
    latest[filename] = (source_id, result)
    show_code("Código propuesto", proposed)
    title("Comparación con el archivo original")
    show_diff(result.get("cambio.diff", ""))
    jobs = github.get(path + "/jobs", per_page=40)["jobs"]
    if not any(job["name"] == "validar" and job["conclusion"] == "success" for job in jobs):
        raise GitHubError("La propuesta aún no tiene pytest y Docker validados.")
    print(color("Validación correcta · pytest y Docker", "1;32"))
    if not yes("¿Crear rama, commit y pull request con esta propuesta?"):
        return
    run_workflow(github, "publicar-propuesta.yml", {"origen": str(source_id)})
    prs = github.get("/pulls", state="open", base="main",
                     head=f"{REPO.split('/')[0]}:gemini/correccion-{source_id}")
    if not prs:
        raise GitHubError("GitHub terminó la publicación. Consulta el enlace de la ejecución para ver el PR.")
    print(color("Pull request abierto:", "1;32"), visible(prs[0]["html_url"]))


def authorize_pending_checks(github, pr):
    workflows = {"test.yml", "contenedor.yml", "analisis-ia.yml"}
    runs = github.get("/actions/runs", event="pull_request", branch=pr["head"]["ref"],
                      head_sha=pr["head"]["sha"], per_page=50)["workflow_runs"]
    pending = [
        run["id"] for run in runs
        if run["conclusion"] == "action_required"
        and run["path"] in {f".github/workflows/{name}" for name in workflows}
        and any(item["number"] == pr["number"] for item in run["pull_requests"])
    ]
    if not pending:
        return False
    if yes("GitHub pide autorización para correr los checks. ¿Ejecutarlos ahora?"):
        for run_id in pending:
            github.call(f"/actions/runs/{run_id}/approve", "POST")
        print("Checks solicitados. Vuelve a abrir este PR desde el menú para consultar su estado.")
    return True


def review_pr(github):
    title("Propuestas abiertas")
    prs = [pr for pr in github.get("/pulls", state="open", base="main", per_page=50)
           if proposal_branch(pr)]
    if not prs:
        print("No hay propuestas abiertas.")
        return
    index = choose([f"#{pr['number']} · {pr['title']}" for pr in prs])
    if index is None:
        return
    number = prs[index]["number"]
    pr = github.get(f"/pulls/{number}")
    sha = pr["head"]["sha"]
    if not proposal_branch(pr) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise GitHubError("GitHub devolvió un PR fuera de este flujo.")
    files = github.get(f"/pulls/{number}/files", per_page=100)
    if not files or any(item["filename"] not in FILES or not item.get("patch") for item in files):
        raise GitHubError("Revisa el diff completo en GitHub antes de integrar.")
    base = pr["base"]["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise GitHubError("GitHub devolvió una base de PR inválida.")
    comparison = github.get(f"/compare/{base}...{sha}")
    original = comparison["merge_base_commit"]["sha"]
    for item in files:
        filename = item["filename"]
        show_code(f"Antes · {filename} · {original[:8]}", read_code(github, filename, original))
        show_code(f"Después · {filename} · {sha[:8]}", read_code(github, filename, sha))
        title(f"Diff · {filename}")
        show_diff(item["patch"])
    print(f"PR #{number} · {sha[:8]} · {visible(pr['html_url'])}")
    if authorize_pending_checks(github, pr):
        return
    verify_merge(github, pr, sha)
    if yes(f"¿Integrar PR #{number} en main?"):
        result = github.call(f"/pulls/{number}/merge", "PUT",
                             json={"sha": sha, "merge_method": "merge"}).json()
        if not result.get("merged"):
            raise GitHubError("GitHub no confirmó el merge. Consulta el PR.")
        print(color("Cambio integrado en main.", "1;32"))


def run_pytest():
    title("Pruebas locales")
    result = subprocess.run([sys.executable, "-m", "pytest", "-v"], cwd=ROOT, check=False)
    print(color("Pruebas correctas." if result.returncode == 0 else "pytest terminó con errores.",
                "1;32" if result.returncode == 0 else "1;31"))


def main():
    github = GitHub(os.getenv("PANEL_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN"))
    filename = "calculadora.py"
    latest = {}
    while True:
        try:
            title("CALCULADORA  /  MANTENIMIENTO")
            print(f"  Repositorio   {REPO}\n  Archivo       {color(filename, '1;36')}")
            print(TASKS)
            option = input("Selecciona una opción: ").strip()
            if option == "0":
                return
            if option == "1":
                title("Archivos del repositorio")
                index = choose(FILES)
                if index is not None:
                    filename = FILES[index]
            elif option == "2":
                review(github, filename, latest)
            elif option == "3":
                run_pytest()
            elif option == "4":
                review_pr(github)
            elif option == "5":
                calcular()
            elif option == "6":
                show_code(f"Código actual · {filename} · main", read_code(github, filename, "main"))
            elif option == "7":
                show_review(github, filename, latest)
            else:
                print("Elige una opción del menú.")
        except GitHubError as error:
            print(color("Error: " + visible(str(error)), "1;31"))
        except KeyboardInterrupt:
            print("\nAcción cancelada. Si ya se lanzó un workflow, sigue en GitHub.")
        except EOFError:
            return


if __name__ == "__main__":
    main()
