<!-- SPDX-FileCopyrightText: 2026 APS Conecta -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Novedades de Territorio

## 0.84.3 - 2026-12-26

- El mapa se abre donde lo dejaste, también después de cerrar sesión y en otro computador.
- Al dibujar o medir, un clic sobre un grupo de pines ya no cierra la figura.
- La hoja que sale con «Imprimir» muestra su título, el mapa y la leyenda también en Firefox. Antes salía en blanco.
- La página del mapa y la sección de administración empiezan con el indicador de carga de Nextcloud. Si Territorio no ha empezado en 20 segundos, una línea lo dice.
- «Guardar», «Exportar» y el botón que confirma una importación conservan su nombre mientras trabajan.
- Quien administra el servidor encuentra dentro de la aplicación los dos programas que preparan los límites y las unidades vecinales, sin descargarlos de GitHub.

## 0.84.2 - 2026-12-25

- «Deshacer» una importación alcanza también a los registros que nadie editó, aunque después se haya redibujado un sector a su alrededor. «Importaciones recientes» llama «Reasignación automática» a cada redibujo.
- La hoja que sale con «Imprimir» lleva el nombre del establecimiento.
- Al revisar una planilla ODS puedes elegir «Sector» para corregir la clasificación de un sector exportado.
- Al medir o dibujar, un clic sobre el pin de un lugar agrega ese punto y no cierra la figura.
- Esc cancela lo elegido en «Agregar» antes del primer clic.
- En un teléfono se ven completos «Cancelar» y los demás botones al agregar, dibujar o medir.
- Un lector de pantalla anuncia un grupo de pines como «3 lugares».

## 0.84.1 - 2026-12-23

- Al dibujar una línea o un área, o al medir, un clic sobre un pin o un grupo de pines agrega un punto y no acerca el mapa.
- La hoja «Clasificación» de la planilla ODS y sus listas incluyen «Sector».
- El formulario de un registro sin coordenadas dice que se encuentra con el cuadro de búsqueda y en «Tabla».
- Si no se puede quitar una subcategoría, el mensaje dice cómo encontrar los registros que la usan.

## 0.84.0 - 2026-12-22

- «Agregar» dibuja líneas y áreas punto por punto, con la longitud o la superficie a la vista, «Deshacer último punto», «Terminar» y «Cancelar». Un área puede ser un sector o un área personalizada, así que el botón «Dibujar Sector» ya no está.
- Un sector registra su población inscrita y la fecha del conteo, que aparecen en su ficha, en «Análisis» y en las exportaciones ODS, GeoJSON y CSV.

## 0.83.0 - 2026-12-19

- Antes de actualizar, si otro sistema lee los registros de Territorio: esta versión quita la API para otras aplicaciones.
- La aplicación usa la disposición de Nextcloud: navegación con «Mapa», «Tabla» y «Análisis», lista «En esta vista» por categoría y un cuadro de búsqueda flotante que filtra la tabla.
- «Agregar» ubica un lugar con un clic en el mapa. En un teléfono, «Lugar aquí» usa la posición del dispositivo. Al guardar aparece «Guardado» con «Deshacer».
- Pulsar un registro abre su tarjeta, con «Editar», «Mover» y «Retirar». Los detalles y el historial están en el panel lateral derecho, y «Retirar» y «Mover» ofrecen «Deshacer».
- «Ver retirados» y «Restaurar» ya no están. Un registro que retiras vuelve con «Deshacer».
- «Posibles duplicados» ya no está. Una importación reconoce un registro que ya existe solo por su identificador exacto.
- «Capas», sobre el mapa, muestra u oculta cada división territorial y categoría con su cantidad de registros y da acceso a «Editar categorías».
- «Medir» mide distancias y áreas sobre el mapa, e «Imprimir» saca el mapa en una hoja Carta, Legal o A4.
- En «Análisis», «Dentro de» acepta cualquier área y «Ver en el mapa» muestra la selección.
- En un teléfono el mapa se muestra primero y las fichas se abren como hojas desde abajo.
- El mapa vuelve a abrir donde cada persona lo dejó en su navegador.
- Los textos de la aplicación te tratan de «tú».
- El «Límite» de un sector se escribe como un texto.

## 0.82.0 - 2026-12-08

- Los botones, los colores y el tamaño de las letras siguen el tema de la suite. Los colores de las categorías no cambian.
- El ícono de la aplicación es nuevo.

## 0.81.0 - 2026-11-01

- «Análisis» parte con todos los activos registrados y tiene sus propios filtros: mover o filtrar el mapa ya no cambia sus cifras. Puedes llevar una selección al mapa o exportarla.
- «Dibujar área personalizada» crea áreas con nombre que pueden superponerse, sin cambiar los sectores.
- Para agregar un lugar marcas el punto en el mapa y las coordenadas se completan solas. La dirección, el contacto, el horario, las notas y la fuente son opcionales.
- Puedes exportar una planilla ODS, editarla y volver a importarla. Antes de guardar revisas cada fila y eliges cuáles entran. Una celda vacía conserva el dato, una fila que falta no borra nada y la importación se puede deshacer.
- Al revisar un posible duplicado eliges qué dato conservar de cada registro antes de unirlos.
- Territorio se ve siempre en tema claro.
- Al dibujar un sector, cada clic agrega un punto, también sobre un sector vecino.
- «Cancelar» descarta los cambios de un registro, y un clic en el mapa ya no mueve un lugar que solo estás leyendo.
- «Centrar» también funciona con sectores y otras áreas, y «¿Dónde estoy?» centra el mapa cada vez que lo presionas.
- Una importación separa por su dirección los lugares del mismo nombre que no traen coordenadas, y lee archivos KML que antes rechazaba.
- Un registro restaurado toma el sector que le corresponde hoy.
- Los lectores de pantalla anuncian el resultado que recorres con las flechas en el cuadro de búsqueda.

## 0.80.0 - 2026-10-24

- La ficha de un registro tiene un modo de lectura, con «Editar», «Centrar» y enlaces de teléfono y correo, y un modo de edición.
- Al crear una categoría en «Capas», el botón para elegir su pictograma anuncia a los lectores de pantalla el nombre que escribiste.
