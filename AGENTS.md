# Sistema Multi-Agente — `dian-ubl-lakehouse`

Este repositorio implementa un flujo de ingeniería asistido por IA gobernado en Markdown y ejecutado **exclusivamente con modelos Google Gemini** dentro de **Antigravity** y **VS Code**.

Todo agente que opere en este proyecto está sujeto de forma obligatoria e incondicional a las reglas definidas en [.agent/rules/global-standards.md](.agent/rules/global-standards.md), a la política de datos de [SECURITY.md](SECURITY.md) y a las decisiones arquitectónicas vigentes en [docs/adr/](docs/adr/).

---

## 1. Flujo de Trabajo Multi-Agente

Ningún desarrollo se ejecuta de manera aislada ni directa sobre `main`. Cada funcionalidad, ajuste o entregable recorre estrictamente **4 etapas secuenciales**:

```mermaid
flowchart LR
    A["1. Orquestador (Gemini 4 Neon | High)"] --> B["2. Especialista (Gemini 4 Carbon / Neon / Hydrogen)"]
    B --> C["3. Auditor QA/Sec (Gemini 4 Carbon | High)"]
    C --> D["4. Revisión Humana y PR en GitHub"]
    C -. "Hallazgos / Ajustes" .-> B
```

1. **Inicio en el Orquestador (`00-orchestrator` — `Gemini 4 Neon` | Thinking: `High`):**
   - Recibe el hito o requerimiento, valida coherencia contra `README.md` y `docs/adr/`, descompone el alcance en tareas atómicas y define qué especialista debe actuar junto con el **modelo exacto de Gemini 4** y el **nivel de pensamiento (`Low`, `Medium` o `High`)** a seleccionar en Antigravity.
2. **Ejecución con el Especialista Asignado (`01`, `02` o `04` — `Gemini 4 Carbon` / `Gemini 4 Neon` / `Gemini 4 Hydrogen`):**
   - El especialista presenta **primero su plan técnico** (*Plan-First*) y espera confirmación explícita antes de crear o modificar archivos dentro de los límites estrictos de su rol.
3. **Compuerta del Auditor QA/Sec (`03-qa-sec-auditor` — `Gemini 4 Carbon` | Thinking: `High`):**
   - Realiza revisión crítica del entregable, diseña/ejecuta pruebas con `pytest` y `dbt test`, valida casos borde contables/XML/TRM y audita que existan cero secretos hardcodeados y cero PII o facturas reales. Si detecta brechas, devuelve hallazgos accionables al especialista.
4. **Cierre con Revisión Humana y Pull Request:**
   - El ingeniero responsable inspecciona el `git diff` y autoriza explícitamente (`"sí, procede"`) el commit y push en la rama secundaria tras la verificación de seguridad. Finalmente abre y fusiona el **Pull Request** hacia `main` manualmente en el navegador mediante la URL directa de GitHub entregada por el agente.

---

## 2. Catálogo de Agentes y Modelos Gemini 4

| Agente | Ruta de Archivo | Responsabilidad Principal | Modelo Gemini 4 | Nivel de Pensamiento (Thinking) |
| :--- | :--- | :--- | :--- | :--- |
| **00 - Orquestador** | `.agent/agents/00-orchestrator.md` | Descompone hitos en tareas pequeñas, asigna qué agente debe actuar junto con el modelo exacto y nivel de pensamiento en Antigravity, y verifica cumplimiento contra `README.md` y `docs/adr/`. | **Gemini 4 Neon** | **High** |
| **01 - Data Engineer** | `.agent/agents/01-data-engineer.md` | Generador XML UBL 2.1 sintético con casos borde, parser con Pydantic, cliente API TRM (`datos.gov.co`) e ingesta idempotente en Python. | **Gemini 4 Carbon** | **Medium** (subir a **High** en lógica compleja de XML/idempotencia) |
| **02 - dbt & BI Architect** | `.agent/agents/02-dbt-bi-architect.md` | Capas Medallion (Bronze/Silver/Gold) en DuckDB + dbt, esquema estrella, reglas de cuadre contable (IVA, retenciones, notas crédito, TRM en festivos) y modelo semántico para Power BI. | **Gemini 4 Neon** | **Medium** (subir a **High** en reglas fiscales/cuadre contable) |
| **03 - QA & Sec Auditor** | `.agent/agents/03-qa-sec-auditor.md` | Revisión crítica de código, pruebas unitarias/integración con `pytest`, tests de calidad de datos, verificación de seguridad y detección de casos borde. | **Gemini 4 Carbon** | **High** |
| **04 - Docs & DevOps** | `.agent/agents/04-docs-devops.md` | Documentación técnica, diccionario de datos, `Dockerfile`, `docker-compose.yml` y pipelines CI en `.github/workflows/`. | **Gemini 4 Hydrogen** | **Low** (documentación) / **Medium** (Docker y CI/CD) |

---

## 3. Reglas Transversales y Modo de Uso en Antigravity

- **Gobernanza siempre activa:** Las reglas innegociables residen en `.agent/rules/global-standards.md` (protección de `main` bajo GitHub Flow, datos 100 % sintéticos sin PII, cero secretos usando `.env.example`, planificación previa obligatoria, *Conventional Commits*, Python tipado/modular y SQL limpio en `dbt`).
- **Cómo invocar un turno de trabajo:**
  1. Selecciona en Antigravity el **Modelo Gemini 4** y el **nivel de pensamiento (`Low`, `Medium` o `High`)** correspondientes a la etapa activa según la tabla anterior.
  2. Indica el perfil del agente que asume el turno (ej. `@.agent/agents/00-orchestrator.md` al abrir un hito, luego el especialista asignado y finalmente `@.agent/agents/03-qa-sec-auditor.md`).
  3. Revisa y aprueba el plan propuesto por el agente antes de autorizar cambios en archivos.

---

## 4. Protocolo Git y Pull Requests

- **Comandos permitidos solo en ramas secundarias:** Antigravity puede ejecutar `git checkout -b`, `git add`, `git commit` (*Conventional Commits*) y `git push -u origin <rama>` **únicamente en ramas secundarias** (`feat/`, `fix/`, `docs/`, `chore/`, `refactor/`, `test/`, `ci/`). Queda estrictamente prohibido tocar `main`.
- **Verificación y confirmación previa obligatoria:** Antes de cada `commit` o `push`, el agente **DEBE** mostrar `git status`, confirmar que no hay secretos ni datos reales/PII y esperar la confirmación explícita del usuario (`"sí, procede"`).
- **Sin creación de PRs por CLI (`gh`):** El agente **NO** intenta crear Pull Requests vía CLI (`gh` / GitHub CLI); al finalizar el `git push`, entrega únicamente la URL directa de GitHub para que el usuario abra y fusione el Pull Request manualmente en el navegador.
