# Dashboard del proyecto

Sitio estático para GitHub Pages. La página solo lee `data/dashboard.json` en el navegador; no conecta con DuckDB ni contiene una API. El JSON se puede exportar de las salidas guardadas del notebook principal o recalcular desde Gold, y debe revisarse antes de publicarlo.

## Generar los datos agregados

El notebook principal ya contiene las tablas agregadas y las métricas de E3 en sus salidas ejecutadas. Para preparar una copia pública de esas salidas sin volver a cargar archivos fuente ni necesitar el módulo Python de DuckDB, desde la raíz ejecutamos:

```powershell
python dashboard/exportar_desde_notebook.py
```

El exportador usa solo salidas guardadas del notebook; no lee datos crudos. El JSON contiene perfiles agregados y promedios semanales por modelo. No incluye claves de usuario ni filas individuales. Los grupos por cuartil tienen 54 usuarios. En la tendencia semanal se muestra una cota inferior conservadora: cada usuario puede aportar como máximo siete filas a un modelo durante una semana; solo se conservan grupos cuya cota alcanza 10.

Si se vuelven a ejecutar o cambian las cifras del notebook, primero lo guardamos y luego volvemos a generar el JSON. Antes de publicar, revisamos manualmente el JSON, sus conteos y el texto visible. El JSON será público al desplegar el sitio.

Como alternativa, `generar_datos.py` vuelve a calcular agregados exactos desde `datos/gold/` y requiere el módulo Python de DuckDB.

## Vista previa local

Desde la raíz del repositorio:

```powershell
python -m http.server 8000 --directory dashboard
```

Abrimos `http://localhost:8000`. No se recomienda abrir `index.html` directamente porque el navegador puede bloquear la lectura local del JSON.

## Publicar en GitHub Pages

El workflow `.github/workflows/deploy-pages.yml` solo se ejecuta manualmente y rechaza la publicación si falta el JSON agregado. Después de aprobar los datos y el sitio, configuramos **Settings → Pages → Build and deployment → Source: GitHub Actions**, confirmamos que `dashboard/data/dashboard.json` fue revisado y subido, y ejecutamos **Actions → Deploy dashboard to GitHub Pages → Run workflow** sobre `main`. El repositorio actual es público y la página también será accesible públicamente.

## Qué muestra

- usuarios y período cubierto, con frecuencia cardíaca y pasos promedio;
- actividad por cuartil descriptivo de frecuencia cardíaca en reposo;
- tendencia semanal de pasos por modelo de reloj, con filtro;
- comparación agregada de las métricas E3.

Las comparaciones son descriptivas: no indican causalidad ni tienen uso clínico.
