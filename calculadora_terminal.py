"""Menú de mantenimiento para la calculadora del repositorio."""
import argparse
import base64
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import quote

from panel.app import LIMIT, GitHub, GitHubError, REPO, proposal_branch, verify_merge

ROOT = Path(__file__).resolve().parent
COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
TASKS = """
  1   Ver archivos
  2   Ejecutar pruebas con pytest
  3   Historial de pull requests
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


def python_files(github, sha):
    tree = github.get(f"/git/trees/{sha}", recursive="1")
    if tree.get("truncated"):
        raise GitHubError("GitHub no entregó el listado completo de archivos.")
    return sorted(item["path"] for item in tree["tree"]
                  if item["type"] == "blob" and item["mode"] in {"100644", "100755"}
                  and item["path"].endswith(".py")
                  and all(char.isprintable() for char in item["path"]))


def read_code(github, filename, ref):
    data = github.get("/contents/" + quote(filename), ref=ref)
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


def artifact_for(github, run_id, name):
    artifacts = github.get(f"/actions/runs/{run_id}/artifacts", per_page=30)["artifacts"]
    item = next((entry for entry in artifacts if entry["name"] == name and not entry["expired"]), None)
    if item is None:
        raise GitHubError("La ejecución no tiene un resultado descargable.")
    return github.files(item)


def ensure_current(github, sha):
    if github.get("/git/ref/heads/main")["object"]["sha"] != sha:
        raise GitHubError("main cambió. Vuelve a abrir el archivo para revisar la versión actual.")


def comment_on_code(github, filename, sha):
    ensure_current(github, sha)
    run_id = run_workflow(github, "analisis-ia.yml", {"archivo": filename})
    if github.get(f"/actions/runs/{run_id}")["head_sha"] != sha:
        raise GitHubError("main cambió antes de iniciar el análisis. Vuelve a abrir el archivo.")
    result = artifact_for(github, run_id, "revision-gemini")
    title("Comentarios de Gemini")
    print(visible(result["revision.md"]))


def show_proposal(result):
    title("Diagnóstico")
    print(visible(result.get("diagnostico.txt", "Sin diagnóstico disponible.")))
    proposed = result.get("propuesta.txt")
    if not proposed:
        print("Gemini no propuso un cambio.")
        return "", ""
    show_code("Código propuesto", proposed)
    diff = result.get("cambio.diff", "")
    title("Líneas que cambiarían")
    show_diff(diff)
    return proposed, diff


def review(github, filename, sha):
    ensure_current(github, sha)
    prompt = input("¿Qué quieres corregir? (Enter para revisión general): ").strip()
    prompt = prompt or "Revisa el archivo y propón una mejora concreta si encuentras un problema."
    if len(prompt) > 2000:
        raise GitHubError("La solicitud debe tener hasta 2000 caracteres.")
    source_id = run_workflow(github, "correccion-ia.yml", {
        "archivo": filename, "solicitud": prompt, "simulacion": "true",
    }, require_success=False)
    path = f"/actions/runs/{source_id}"
    run = github.get(path)
    if run["head_sha"] != sha:
        raise GitHubError("main cambió antes de generar la propuesta. Vuelve a abrir el archivo.")
    result = artifact_for(github, source_id, "propuesta-gemini")
    proposed, diff = show_proposal(result)
    if not proposed:
        return
    jobs = github.get(path + "/jobs", per_page=40)["jobs"]
    if run["conclusion"] != "success" or not any(
        job["name"] == "validar" and job["conclusion"] == "success" for job in jobs
    ):
        raise GitHubError("La propuesta no pasó toda la validación. No se publicará.")
    print(color("Validación correcta · pytest y Docker", "1;32"))
    if not yes("¿Aceptar la propuesta?"):
        return
    destination = choose(["Abrir solo el pull request",
                          "Abrir el PR e implementar en main si todos los checks pasan"])
    if destination is None:
        return
    run_workflow(github, "publicar-propuesta.yml", {"origen": str(source_id)})
    prs = github.get("/pulls", state="open", base="main",
                     head=f"{REPO.split('/')[0]}:gemini/correccion-{source_id}")
    if not prs:
        raise GitHubError("GitHub terminó la publicación. Consulta el enlace de la ejecución para ver el PR.")
    pr = prs[0]
    print(color("Pull request abierto:", "1;32"), visible(pr["html_url"]))
    if destination == 1:
        implement(github, pr, filename, proposed)
    if choose(["Comparar los cambios", "Volver al menú principal"]) == 0:
        title("Comparación de cambios")
        show_diff(diff)


def authorize_pending_checks(github, pr, approved):
    runs = github.get("/actions/runs", event="pull_request", branch=pr["head"]["ref"],
                      head_sha=pr["head"]["sha"], per_page=50)["workflow_runs"]
    for run in runs:
        if (run["id"] not in approved and run["conclusion"] == "action_required"
                and run["path"] in {".github/workflows/test.yml", ".github/workflows/contenedor.yml",
                                   ".github/workflows/analisis-ia.yml"}
                and any(item["number"] == pr["number"] for item in run["pull_requests"])):
            github.call(f"/actions/runs/{run['id']}/approve", "POST")
            approved.add(run["id"])


def implement(github, pr, filename, proposed):
    number, sha = pr["number"], pr["head"]["sha"]
    pull = f"/pulls/{number}"
    if not proposal_branch(pr) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise GitHubError("El PR está fuera del flujo de propuestas.")
    files = github.get(pull + "/files", per_page=2)
    if [item["filename"] for item in files] != [filename] or read_code(github, filename, sha) != proposed:
        raise GitHubError("El contenido del PR difiere de la propuesta aceptada.")
    print("Esperando pytest, Docker y revisión de Gemini…")
    deadline = time.monotonic() + 8 * 60
    approved = set()
    while True:
        current = github.get(pull)
        if current["head"]["sha"] != sha:
            raise GitHubError("El código del PR cambió durante la espera. Revísalo en GitHub.")
        if current.get("merged"):
            print(color("Este PR ya está integrado en main.", "1;32"))
            return
        if current["state"] != "open":
            raise GitHubError("El PR se cerró durante la espera sin integrarse.")
        authorize_pending_checks(github, current, approved)
        try:
            verify_merge(github, current, sha)
            break
        except GitHubError as error:
            if error.status or current["mergeable"] is False or time.monotonic() >= deadline:
                raise GitHubError(f"El PR sigue disponible en GitHub: {error}") from error
        time.sleep(8)
    result = github.call(pull + "/merge", "PUT", json={"sha": sha, "merge_method": "merge"}).json()
    if not result.get("merged"):
        raise GitHubError("GitHub no confirmó el merge. Consulta el PR.")
    print(color("Cambio integrado en main.", "1;32"))


def view_files(github):
    sha = github.get("/git/ref/heads/main")["object"]["sha"]
    files = python_files(github, sha)
    if not files:
        print("No se encontraron archivos Python en main.")
        return
    index = choose(files)
    if index is None:
        return
    filename = files[index]
    show_code(f"{filename} · main · {sha[:8]}", read_code(github, filename, sha))
    title("¿Qué quieres hacer con este código?")
    action = choose(["Pedir comentarios sobre mejoras y vulnerabilidades",
                     "Analizar errores y proponer código", "Volver al menú principal"])
    if action == 0:
        comment_on_code(github, filename, sha)
    elif action == 1:
        review(github, filename, sha)


def history(github):
    page = 1
    while True:
        title("Historial de pull requests")
        prs = github.get("/pulls", state="all", per_page=20, page=page,
                         sort="created", direction="desc")
        if not prs:
            print("No hay más pull requests.")
            return
        entries = [f"#{pr['number']}  {pr['title']}" for pr in prs]
        if len(prs) == 20:
            entries.append("Ver la página siguiente")
        selection = choose(entries)
        if selection is None:
            return
        if selection == len(prs):
            page += 1
            continue
        pr = github.get(f"/pulls/{prs[selection]['number']}")
        status = "Integrado" if pr.get("merged_at") else {"open": "Abierto", "closed": "Cerrado"}[pr["state"]]
        title(f"PR #{pr['number']} · {visible(pr['title'])}")
        print(f"Estado: {status}\nAutor: {visible(pr['user']['login'])}\nFecha: {pr['created_at']}")
        print(f"Archivos: {pr['changed_files']} · +{pr['additions']} / -{pr['deletions']}")
        print(visible(pr["html_url"]))
        if pr.get("body"):
            print("\n" + visible(pr["body"]))
        return


def run_pytest():
    title("Pruebas locales")
    result = subprocess.run([sys.executable, "-m", "pytest", "-v"], cwd=ROOT, check=False)
    print(color("Pruebas correctas." if result.returncode == 0 else "pytest terminó con errores.",
                "1;32" if result.returncode == 0 else "1;31"))


def main():
    github = GitHub(os.getenv("PANEL_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN"))
    while True:
        try:
            title("CALCULADORA  /  MANTENIMIENTO")
            print(f"  Repositorio   {REPO}")
            print(TASKS)
            option = input("Selecciona una opción: ").strip()
            if option == "0":
                return
            if option == "1":
                title("Archivos Python del repositorio")
                view_files(github)
            elif option == "2":
                run_pytest()
            elif option == "3":
                history(github)
            else:
                print("Elige una opción del menú.")
        except GitHubError as error:
            print(color("Error: " + visible(str(error)), "1;31"))
        except KeyboardInterrupt:
            print("\nAcción cancelada. Si ya se lanzó un workflow, sigue en GitHub.")
        except EOFError:
            return


def cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("--resultado", type=int, metavar="ID",
                        help="Muestra una propuesta ya iniciada sin enviar otra solicitud")
    args = parser.parse_args()
    if args.resultado is None:
        main()
        return
    github = GitHub(os.getenv("PANEL_GITHUB_TOKEN") or os.getenv("GITHUB_TOKEN"))
    try:
        run = github.get(f"/actions/runs/{args.resultado}")
        print(visible(run["html_url"]))
        if run["path"] != ".github/workflows/correccion-ia.yml":
            raise GitHubError("El ID no corresponde a una ejecución de corrección.")
        if run["status"] != "completed":
            raise GitHubError("GitHub todavía está procesando esta propuesta.")
        show_proposal(artifact_for(github, args.resultado, "propuesta-gemini"))
        print("Resultado de GitHub:", visible(run["conclusion"]))
    except GitHubError as error:
        parser.exit(1, f"Error: {visible(str(error))}\n")


if __name__ == "__main__":
    cli()
