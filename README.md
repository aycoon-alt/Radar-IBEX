# IBEX Radar

Aplicación Flask para investigación privada del mercado español, preparada para Render y GitHub. Sin claves de fuentes de pago.

## Publicación en Render

1. Descomprime el ZIP. Sube **todos los archivos** directamente a la raíz de un nuevo repositorio privado de GitHub (incluidos `index.html`, `server.py` y `requirements.txt`). No hay carpetas de plantillas que subir.
2. En Render crea un Web Service gratuito desde el repositorio. Build: `pip install -r requirements.txt`. Start: `gunicorn --workers 1 --threads 4 --timeout 90 server:app`. Health check: `/health`.
3. En Environment añade `APP_USER` = `admin`, `APP_PASSWORD` = una contraseña fuerte elegida por ti (o usa Blueprint con render.yaml para generarla). Entra con ese usuario y contraseña. Render tiene HTTPS. No compartas la contraseña.
4. Si el CSV contiene acciones de otras bolsas puedes verlas con el filtro «Todos los importados». Para el IBEX, crea la lista con los 35 componentes y descarga todas las pestañas y columnas.

Render gratuito puede apagarse y perder archivos locales al reiniciar o desplegar otra versión. SQLite guarda temporalmente noticias, instantáneas y simulación. Exporta el registro de operaciones; conserva los CSV originales para reconstruir las series. No incluye una base de datos persistente externa ni un despliegue ya realizado. 

## Datos

- Investing: cartera → menú de tres puntos → Descargar cartera → Todas las pestañas y columnas disponibles. Importa el CSV con la fecha de sesión real. Se han probado las columnas del CSV real del usuario (incluyendo valores con decimal español y volúmenes M). No se distribuye ese CSV privado.
- No se automatiza la extracción de Investing; no hay API pública oficial disponible. El navegador consulta el estado de la aplicación cada 30 segundos, pero solo cambia la cotización cuando llega un CSV nuevo. La hora se interpreta como Madrid y la fecha se elige manualmente. El indicador de antigüedad no garantiza tiempo real ni calidad de la fuente.
- News: registro manual de titulares y, opcionalmente, lector de RSS. Si dispones de URLs RSS autorizadas, añade `NEWS_RSS_URLS` en Render, separadas por coma, y pulsa Consultar RSS. Se aceptan RSS 2.0 HTTPS con pubDate; se compara nombre/símbolo con titular; no se presume cobertura completa. CNMV: https://www.cnmv.es/portal/gpage?id=RSS. Esta instalación no contiene un feed automático de noticias preconfigurado ni probado en directo. El análisis léxico es limitado; no utiliza API de IA. 
- Las 35 empresas del universo se configuran en GROUPS dentro de server.py. Lista inicial basada en composición BME de diciembre 2025 y aviso 17/2026 (TRE reemplaza ANE); verifica la composición si hay nuevas revisiones. Los sectores son grupos propios de análisis. El promedio de valores importados es una aproximación sectorial/de mercado, no el índice oficial.
- Se muestran puntuaciones heurísticas, no probabilidades. No se garantiza rentabilidad. El gráfico usa el último dato observado de cada intervalo, no velas históricas reales. Se requiere acumular varias importaciones de la misma sesión.
- Evaluación: registra observaciones cualificadas y calcula la variación bid respecto al ask de entrada a partir de otra captura entre 15 y 30 min. No equivale a backtest sin sesgos, ni incluye las comisiones. El simulador sí aplica costes, horquilla y deslizamiento; con precios históricos requiere activación expresa. No envía órdenes. El impuesto por compra se configura manualmente, con valor inicial 0, sin cálculo fiscal individual.

## Local

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python server.py
```

Abre http://localhost:8000. En local sin APP_PASSWORD se permite acceso para pruebas; configura la variable si se sirve en red.

## Pruebas

`python -m unittest -v`. Pruebas de importación, validación, puntuación, cronología, noticias, simulación y autenticación.

## Integrar una fuente autorizada en el futuro

La aplicación tiene una ruta de ingestión preparada para CSV autorizado. Un proveedor que permita exportación programática puede enviar un CSV al endpoint POST /api/import (multipart: file y session, fecha AAAA-MM-DD) mediante HTTPS con la autenticación básica del usuario. La web actualiza el panel cada 30 segundos y comprueba la antigüedad de cada registro. La ruta ya funciona con la importación desde la propia interfaz. No automatiza la web de Investing.

Validación de entrega: 7 pruebas automatizadas superadas, importación real de tres valores mediante la API Flask y prueba del DOM de la interfaz con ese estado (ranking, ficha, simulador y calculadora). Sintaxis JavaScript comprobada. No se pudo lanzar Chromium en el entorno de ejecución, por lo que no se ha verificado el renderizado visual completo. No se ha desplegado en Render ni se ha probado la recepción de cotizaciones en directo durante la sesión.
