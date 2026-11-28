# ChipeoClip

ChipeoClip, tu cortador de videos para sacar clips al instante por link, con subtítulos y tu marca de agua, fácil para creadores, con licencia económica para mantenerlo vivo.

Programa descargable para Windows, simple de usar pero con muchas opciones. Diseño en azul, orgánico y natural. Esta es la **Plantilla 1** aprobada por su creador: es la vista de cómo la gente verá el programa, todavía no es el instalador (.exe).

## Lo que hace

- Pegas el link de un video o de una transmisión en vivo (Kick, TikTok, YouTube) o subes un archivo.
- Descarga del video completo del mismo link.
- El video / en vivo se ve dentro del programa, con reproductor.
- Salida vertical u horizontal.
- Subtítulos automáticos tipo podcast: letra grande, palabra por palabra, resaltando la palabra que se dice; modo podcast con cambio de cámara al que habla.
- Marca de agua con tu logo o tu nombre.
- Quitar silencios.
- Descripción automática de cada clip (de lo que se está hablando), guardada y resumida: se ve un resumen corto y el detalle queda cerrado en un encabezado que se abre solo si quieres.
- Modo rápido: procesa lo más rápido posible, con barra de porcentaje que muestra cómo va (descargado, cortado, subtítulos, carátula, listo).

## Modo gamer

- Detecta la cámara (facecam) de la grabación y la acomoda: cámara arriba o cámara abajo, a elección.
- La cámara va pequeña y bien encuadrada en su ángulo, sin verse estirada ni aplastada, bonita.
- Abajo (o arriba) va la transmisión / el juego, un poco más acercado (zoom), estilo TikTok.

## En vivo, analizando solo

- Mientras el en vivo se está viendo en el programa, el programa lo va analizando y agarra automáticamente cualquier evento emocionante o destacado de cada momento, sin que tengas que tocar nada.
- Botón **Jalar los últimos minutos**: mientras el en vivo sigue, el botón jala hacia atrás los últimos **5 minutos** (también **2 minutos** o **1 minuto**) y de ahí saca **varios clips**.
- Tú eliges cuál o cuáles clips quieres, y ya que eliges, la aplicación los completa: subtítulos, marca de agua, carátula, descripción y publicación.

## Carátula de cada clip

- Cada clip lleva una carátula bien bonita, acorde al tema, hecha con el momento más emocionante.
- La carátula es la portada que se ve desde afuera en las redes sociales, interesante y llamativa.
- Se agrega automáticamente al video y queda solo **1 segundo** al principio; después el clip sigue normal.
- También queda como opción para **descargarla aparte**.

## Publicar

- Sección/plataforma dentro del programa para vincular tus cuentas una sola vez y publicar los clips sin salir del programa: **Facebook, Instagram, TikTok y YouTube**.
- Publicar ahora o programar la publicación.

## Licencia

- Panel de licencia en el menú de la izquierda para activar el programa con una clave.
- Licencia económica (pensada en $3 o $5) para cubrir los gastos y mantener el programa vivo. No es gratis.

## El programa (Fase 1, ya empezado)

- `chipeoclip.py`: la ventana del programa con el diseño azul aprobado (link o archivo, duración, cantidad, vertical u horizontal, barra de progreso con %, panel de Licencia y botón CREAR MIS CLIPS). El menú de la izquierda sí funciona: Cortar, En vivo y Gamer cambian el modo de verdad.
- `clip_engine.py`: el motor. Descarga el video completo por link con yt-dlp (en modo En vivo lo baja desde el principio de la transmisión) y corta los clips con FFmpeg, en vertical 1080x1920 u horizontal 1920x1080, con el audio original.
- Marca de agua: no son letras y no viene ninguna puesta. Cada persona que usa el programa sube su propia imagen sin fondo (PNG transparente) con el botón "Subir mi imagen", y esa imagen es la que sale en sus clips.
- Modo Gamer: el juego se ve grande en vertical y la cámara de la persona va en un cuadrito chiquito arriba o abajo (tú eliges), sin estirarse ni aplastarse. La cámara se agarra de la esquina de arriba a la derecha del video.
- El `.exe` de Windows se crea en una computadora Windows con un solo comando: `pip install pyinstaller yt-dlp` y luego `pyinstaller --onefile --windowed --name ChipeoClip chipeoclip.py`. Queda en la carpeta `dist`. (El archivo para que GitHub lo arme solo ya está hecho, pero GitHub no lo aceptó todavía por un permiso especial que pide para ese tipo de archivo; se agrega después.)
- Para correrlo sin el .exe: instalar Python y FFmpeg, `pip install yt-dlp`, y luego `python chipeoclip.py`.
- Probado el 2026-11-27 con un video real: salieron 2 clips de 1080x1920 con audio AAC y la marca de agua puesta.

## Cómo se cobra la licencia (cuando lleguemos a la Fase 4)

- La licencia vive en dos lugares: el panel de Licencia dentro del programa (donde el cliente pega su clave) y una tienda en internet a nombre del dueño donde la gente paga y recibe la clave automáticamente.
- Tienda recomendada: **Lemon Squeezy**. Abrir la tienda no cuesta mensualidad; cobra 5% + $0.50 por cada venta (con un extra pequeño en ventas fuera de EE. UU. o por PayPal). Genera y envía las claves de licencia solo, se encarga de los impuestos, y paga al dueño dos veces al mes por banco o PayPal.
- Ejemplo con una licencia de $5: la tienda se queda con cerca de $0.85 y al dueño le quedan cerca de $4.15 por venta.
- Alternativa: Gumroad (también genera claves, pero cobra 10% + $0.50 más el procesamiento de la tarjeta, y paga a partir de $100 acumulados; sale más caro para licencias baratas).
- La cuenta de la tienda se crea con el correo del dueño y ahí mismo él conecta su banco o su PayPal para recibir el dinero. Nadie le pide su contraseña: el programa se conecta a la tienda con una llave que el dueño puede apagar cuando quiera.
