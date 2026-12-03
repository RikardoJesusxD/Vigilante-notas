"""
Vigilante de notas - SIGA Web Alumno (Universidad Nacional del Santa).

Entra con tu cuenta, lee "Registro de Calificaciones", compara con la
revision anterior y, si hay una nota nueva, te manda un aviso al celular
con ntfy.

IMPORTANTE: este repositorio es publico, asi que este script NO imprime
notas ni datos personales en los logs. Todo lo sensible viaja solo a ntfy.
"""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

ESTADO = Path("estado.json")
# OJO: el SIGA usa HTTPS en el puerto 80 (https://...:80), no http.
URLS_LOGIN = [
    "https://registro.uns.edu.pe:80/WebAlumno/faces/login.xhtml",
]
ALERTA_TRAS_ERRORES = 4  # avisa si falla 4 veces seguidas (~1 hora)

JS_EXTRAER = r"""
() => {
  const codigo = /^\d+-\d+$/;
  const filas = [...document.querySelectorAll('tr')].filter(tr =>
    [...tr.children].some(td => codigo.test(td.innerText.trim())));
  if (!filas.length) return {cabeceras: [], filas: []};
  const cont = filas[0].closest('.ui-datatable') || filas[0].closest('table');
  const grid = [];
  [...cont.querySelectorAll('thead tr')].forEach((tr, r) => {
    grid[r] = grid[r] || [];
    let c = 0;
    [...tr.children].forEach(th => {
      while (grid[r][c] !== undefined) c++;
      const cs = th.colSpan || 1, rs = th.rowSpan || 1;
      const txt = th.innerText.trim().replace(/\s+/g, ' ');
      for (let i = 0; i < rs; i++) {
        grid[r + i] = grid[r + i] || [];
        for (let j = 0; j < cs; j++) grid[r + i][c + j] = txt;
      }
      c += cs;
    });
  });
  const n = filas[0].children.length;
  const cabeceras = [];
  for (let c = 0; c < n; c++) {
    const partes = [];
    grid.forEach(row => {
      const t = row[c];
      if (t && !partes.includes(t)) partes.push(t);
    });
    cabeceras.push(partes.join(' '));
  }
  return {
    cabeceras,
    filas: filas.map(tr => [...tr.children].map(td => td.innerText.trim())),
  };
}
"""


def secreto(nombre):
    valor = os.environ.get(nombre, "").strip()
    if not valor:
        raise SystemExit(f"Falta el secreto {nombre} en GitHub (Settings > Secrets).")
    return valor


def avisar(titulo, mensaje, prioridad="default"):
    """Manda una notificacion a tu celular mediante ntfy.sh."""
    tema = secreto("NTFY_TOPIC")
    req = urllib.request.Request(
        f"https://ntfy.sh/{tema}",
        data=mensaje.encode("utf-8"),
        headers={"Title": titulo, "Priority": prioridad, "Tags": "mortar_board"},
        method="POST",
    )
    urllib.request.urlopen(req, timeout=30).read()


def sondear(url):
    """Pide la pagina de login SIN navegador y muestra como responde el servidor."""
    cabeceras_ver = ("Content-Type", "Content-Disposition", "Server", "Location", "Content-Length")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "es-PE,es;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            cuerpo = r.read(300)
            print("SONDEO", r.status, r.geturl(), {k: r.headers.get(k) for k in cabeceras_ver})
            print("SONDEO cuerpo:", repr(cuerpo))
    except urllib.error.HTTPError as e:
        print("SONDEO HTTP", e.code, {k: e.headers.get(k) for k in cabeceras_ver})
        print("SONDEO cuerpo:", repr(e.read(300)))
    except Exception as e:
        print("SONDEO error:", type(e).__name__, (str(e).splitlines() or [""])[0][:150])


def diagnostico(page):
    """Imprime datos de la pagina de LOGIN para depurar (nunca texto de paginas con sesion)."""
    try:
        info = page.evaluate(
            """() => {
              const hayClave = !!document.querySelector('input[type=password]');
              return {
                titulo: document.title,
                url: location.origin + location.pathname.split(';')[0],
                inputs: [...document.querySelectorAll('input')].map(i => ({
                  tipo: i.type, id: i.id, name: i.name,
                  placeholder: i.placeholder,
                  visible: !!(i.offsetWidth || i.offsetHeight)})),
                texto: (hayClave || location.pathname.includes('login.xhtml'))
                  ? document.body.innerText.replace(/\\s+/g, ' ').slice(0, 700)
                  : '(omitido: ya no es la pagina de login)',
              };
            }"""
        )
        print("DIAGNOSTICO:", json.dumps(info, ensure_ascii=False)[:1800])
    except Exception:
        print("DIAGNOSTICO: no se pudo leer la pagina")


# Campos reales del login del SIGA (vistos en el diagnostico de la pagina).
SEL_CODIGO = 'input[id="frmLogueo:itUsuario"]'
SEL_DNI = 'input[id="frmLogueo:itSeguridad"]'
SEL_CLAVE = 'input[id="frmLogueo:kbClave"]'  # la clave lleva teclado en pantalla


def censurar(texto, *secretos):
    """Quita tus datos de un texto antes de imprimirlo en un log publico."""
    for s in secretos:
        if s:
            texto = texto.replace(s, "***")
    return texto


def iniciar_sesion(page, codigo, dni, clave):
    """Llena el login y entra. Si falla, el error dice en que paso."""
    paso = "esperar el formulario"
    try:
        page.wait_for_selector(SEL_CODIGO, timeout=30000)
        paso = "escribir el codigo"
        page.locator(SEL_CODIGO).fill(codigo, timeout=15000)
        paso = "escribir el DNI"
        page.locator(SEL_DNI).fill(dni, timeout=15000)

        # La clave se escribe tecla por tecla, como una persona, para que el
        # teclado en pantalla de la pagina registre cada pulsacion.
        paso = "escribir la contrasena"
        caja = page.locator(SEL_CLAVE)
        caja.click(timeout=15000)
        caja.press_sequentially(clave, delay=60)
        try:  # el teclado en pantalla puede tapar el boton: se oculta
            page.get_by_text("Ocultar", exact=True).first.click(timeout=2000)
        except Exception:
            pass

        paso = "pulsar VALIDAR ACCESO"
        boton = page.get_by_role("button", name=re.compile("VALIDAR ACCESO", re.I))
        if boton.count() == 0:
            boton = page.get_by_text(re.compile("VALIDAR ACCESO", re.I))
        boton = boton.first
        try:
            boton.click(timeout=10000)
        except Exception:
            boton.dispatch_event("click", timeout=10000)  # por si algo lo tapa

        paso = "esperar la pantalla de bienvenida"
        page.wait_for_url(re.compile("bienvenido"), timeout=45000)
    except Exception as e:
        lineas = [
            l.strip() for l in str(e).splitlines()
            if l.strip() and "fill(" not in l and "press_sequentially(" not in l
        ]
        detalle = censurar(" | ".join(lineas)[:400], codigo, dni, clave)
        diagnostico(page)
        raise RuntimeError(
            f"Fallo el login en el paso '{paso}': {type(e).__name__}: {detalle}"
        ) from None


JS_HAY_TABLA = r"""
() => [...document.querySelectorAll('td')].some(td => /^\d+-\d+$/.test(td.innerText.trim()))
"""

# Solo estructura de la pagina: NUNCA nombres, notas ni texto del alumno (el log es publico).
JS_DIAG_NOTAS = r"""
() => {
  const rx = /^\d+-\d+$/;
  const visible = e => !!(e.offsetWidth || e.offsetHeight);
  const avisos = [...document.querySelectorAll('.ui-messages, .ui-growl-message, .ui-dialog, .ui-message')]
    .filter(visible).map(e => (e.innerText || '').replace(/\s+/g, ' ').trim())
    .map(t => /sesi|expir|error|inici|dupl|activ|concurr|caduc/i.test(t) ? t.slice(0, 120) : '(texto oculto)')
    .slice(0, 3);
  return {
    ruta: location.pathname.split(';')[0],
    titulo: document.title,
    tablas: document.querySelectorAll('table').length,
    filas: document.querySelectorAll('tr').length,
    celdas_con_codigo_de_curso: [...document.querySelectorAll('td')].filter(td => rx.test(td.innerText.trim())).length,
    desplegables: [...document.querySelectorAll('select, .ui-selectonemenu')]
      .map(s => ({id: s.id, opciones: s.options ? s.options.length : null})).slice(0, 6),
    menu_visible: [...document.querySelectorAll('a, li, span, div')]
      .filter(e => visible(e) && e.children.length === 0 && /^(notas|registro de calificaci|consolidado|historial|certificado)/i.test((e.innerText || '').trim()))
      .map(e => e.innerText.trim().slice(0, 40)).slice(0, 8),
    avisos,
  };
}
"""


def diagnostico_notas(page):
    """Imprime solo la estructura de la pagina de notas (sin datos personales)."""
    try:
        print("DIAGNOSTICO NOTAS:", json.dumps(page.evaluate(JS_DIAG_NOTAS), ensure_ascii=False)[:1500])
    except Exception:
        print("DIAGNOSTICO NOTAS: no se pudo leer la pagina")


def abrir_notas(page, base):
    """Abre 'Registro de Calificaciones': primero por el menu y, si no, por la direccion directa."""
    try:
        page.locator("text=/^notas$/i >> visible=true").first.click(timeout=8000)
        page.locator("text=/registro de calificaci/i >> visible=true").first.click(timeout=8000)
        page.wait_for_url(re.compile("notasRegistro"), timeout=15000)
        print("Notas: abierto por el menu")
    except Exception:
        print("Notas: el menu no funciono, pruebo la direccion directa")
        page.goto(base + "/WebAlumno/faces/pages/notasRegistro.xhtml", wait_until="domcontentloaded")
        print("Notas: abierto por la direccion directa")
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except Exception:
        pass


def cerrar_sesion(page):
    """Cierra la sesion para no dejar sesiones abiertas en el SIGA."""
    try:
        page.get_by_text(re.compile("CERRAR SESI", re.I)).first.click(timeout=5000)
        page.wait_for_timeout(1500)
        print("Sesion cerrada")
    except Exception:
        print("No pude cerrar la sesion (se cerrara sola por tiempo)")


def leer_notas():
    """Inicia sesion en el SIGA y devuelve {'cabeceras': [...], 'filas': [[...]]}."""
    from playwright.sync_api import sync_playwright

    codigo, dni, clave = secreto("UNS_CODIGO"), secreto("UNS_DNI"), secreto("UNS_PASS")

    with sync_playwright() as p:
        navegador = p.chromium.launch(headless=True)
        ctx = navegador.new_context(
            locale="es-PE",
            timezone_id="America/Lima",
            viewport={"width": 1400, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        ctx.set_default_timeout(45000)
        page = ctx.new_page()

        abierto = False
        for url in URLS_LOGIN:
            try:
                resp = page.goto(url, wait_until="domcontentloaded")
                codigo_http = resp.status if resp else "?"
                print(f"Abri {url} -> HTTP {codigo_http}")
                if resp and resp.status < 400:
                    abierto = True
                    break
            except Exception as e:
                motivo = (str(e).splitlines() or [""])[0][:150]
                print(f"No pude abrir {url}: {motivo}")
        if not abierto:
            sondear(URLS_LOGIN[0])
            diagnostico(page)
            raise RuntimeError("No se pudo abrir la pagina de login (bloqueo o sitio caido?)")

        iniciar_sesion(page, codigo, dni, clave)

        print("Login correcto")
        base = page.url.split("/WebAlumno/")[0]
        try:
            abrir_notas(page, base)
            try:
                page.wait_for_function(JS_HAY_TABLA, timeout=30000)
            except Exception:
                diagnostico_notas(page)
                raise RuntimeError("No aparecio la tabla de notas (ver DIAGNOSTICO NOTAS)") from None
            datos = page.evaluate(JS_EXTRAER)
            print(f"Filas leidas: {len(datos['filas'])}")
        finally:
            cerrar_sesion(page)
            navegador.close()

    if not datos["filas"]:
        raise RuntimeError("No encontre la tabla de notas en la pagina")
    return datos


def a_estado(datos):
    """Convierte la tabla en {'curso': {'columna': 'valor'}} solo con celdas con valor."""
    cab = datos["cabeceras"]
    estado = {}
    for fila in datos["filas"]:
        i = next((k for k, v in enumerate(fila) if re.fullmatch(r"\d+-\d+", v)), 0)
        nombre = fila[i + 1] if i + 1 < len(fila) else ""
        curso = f"{fila[i]} {nombre}".strip()
        valores = {}
        for k, v in enumerate(fila):
            if k in (i, i + 1) or not v:
                continue
            etiqueta = cab[k] if k < len(cab) and cab[k] else f"columna {k + 1}"
            if etiqueta in valores:
                etiqueta = f"{etiqueta} ({k + 1})"
            valores[etiqueta] = v
        estado[curso] = valores
    return estado


def comparar(antes, ahora):
    """Devuelve una lista de frases con lo que cambio o aparecio."""
    cambios = []
    for curso, vals in ahora.items():
        nombre = curso.split(" ", 1)[-1]
        previo = antes.get(curso)
        if previo is None:
            cambios.append(f"{nombre}: curso nuevo en la lista")
            continue
        for etiqueta, valor in vals.items():
            viejo = previo.get(etiqueta)
            if viejo != valor:
                extra = f" (antes {viejo})" if viejo else ""
                cambios.append(f"{nombre} - {etiqueta}: {valor}{extra}")
    return cambios


def guardar(estado):
    ESTADO.write_text(json.dumps(estado, ensure_ascii=False), encoding="utf-8")


def main():
    guardado = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}

    try:
        notas = a_estado(leer_notas())
    except Exception as e:
        errores = guardado.get("errores", 0) + 1
        guardado["errores"] = errores
        guardar(guardado)
        detalle = (str(e).splitlines() or [""])[0][:450]
        print(f"Error {errores} seguido(s): {type(e).__name__}: {detalle}")
        if errores == ALERTA_TRAS_ERRORES:
            avisar(
                "El vigilante de notas tiene problemas",
                f"Fallo {errores} veces seguidas. Ultimo error: {detalle}",
            )
        return

    anterior = guardado.get("notas")
    if anterior is None:
        avisar(
            "Vigilante de notas activado",
            f"Lei {len(notas)} cursos. Te avisare cuando aparezca una nota nueva.",
        )
        print("Primera lectura guardada.")
    else:
        cambios = comparar(anterior, notas)
        print(f"Revision OK. Cambios detectados: {len(cambios)}")
        if cambios:
            avisar("Nueva nota en el SIGA", "\n".join(cambios[:15]), "high")

    # Se guarda al final: si el aviso falla, se reintenta en la siguiente vuelta.
    guardar({"notas": notas, "errores": 0})


if __name__ == "__main__":
    main()
