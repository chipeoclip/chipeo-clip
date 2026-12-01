# Biblioteca de personajes — Fruti Novela y Novela de Lobos

Registro oficial de personajes pedido por el dueño (2026-12-01).
Las IMÁGENES de las fichas no viven en GitHub (la conexión de Muse con GitHub
solo sube archivos de texto). Las fotos quedan guardadas en el espacio de
Muse del dueño y el programa las usa desde la computadora en
`~/ChipeoClip/fruti_fichas`. Este archivo es el registro escrito: personajes,
variantes y reglas, para que el programa y la web tengan de dónde coger.

## Fruti Novela — fichas base (cuerpo normal, un poquito llenito, 3D realista tipo Pixar)
Fresa (heroína) · Banana (el infiel) · Naranja (la esposa traicionada) ·
Piña (la rival) · Cereza (la rival intrigante) · Aguacate (el villano rico) ·
Uva (la abuela de los secretos) · Limón (el intrigante) · Mango (el rival
encantador) · Coco (el presentador) · Sandía (la madre del secreto) ·
Manzana (la presentadora) · Melón (el padre) · Pera (el caballero orgulloso).
Descripciones exactas: `FICHAS_3D` en `fruti_engine.py`.

## Frutas nuevas pedidas por el dueño (2026-12-01)
Guayaba · Melocotón · Tomate · Pepino · Lechuga · Berenjena · Caña.

## Variantes de cuerpo (para TODOS los personajes)
1. Flaco (bien flaco) · 2. Normal · 3. Fuerte (musculoso) · 4. Gordo.
El guion elige el cuerpo de cada personaje; la cara y la ropa no cambian.

## Variantes de pelo (solo personajes mujer)
Pelo corto · pelo largo · pelo súper largo · pelo rizo · pelo lacio.

## Expresiones (para TODOS los personajes — el guion coge de aquí)
Boca moviéndose al hablar (sincronía con la voz) · sonrisa · llanto con
lágrimas · tristeza · alegría/felicidad · enojo. Movimiento realista en las
escenas: la foto del personaje se anima (imagen→video) con la expresión que
pida la línea del guion.

## Novela de Lobos (proyecto aparte, REALISTA — no caricatura)
Personas de carne y hueso que se convierten en lobos de verdad, con poderes.
Cada personaje tiene DOS fichas: su forma de persona y su forma de lobo,
con rasgos que se corresponden (pelo de la persona = pelaje del lobo).
Elenco inicial: el Rey de los Lobos · Lobo Blanco · Lobo Gris · Lobo Rojo ·
Lobo Azul. Mismo sistema que Fruti Novela: guion → escenas → voces →
subtítulos, con la transformación como escena especial.

## Profesiones y ropa (COMPLETO: 128 imágenes, 16 personajes × 8 looks)
Cada personaje tiene su vestuario por oficio, con su ropa de trabajo:
mecánico · heladero · lechero · campesino · albañil · plomero ·
elegante millonario (ropa de vestir fina) · pobre (ropa muy pobre).
Hombres: Banana, Aguacate, Limón, Mango, Coco, Melón, Pera, Tomate, Pepino.
Mujeres: Fresa, Cereza, Naranja, Piña, Sandía, Manzana, Uva.
Las mujeres además cubren los papeles de linda, dulce, malvada, villana,
egoísta, millonaria, rica, pobre y trabajadora; los hombres igual.
Pendiente: los looks de las 5 frutas más nuevas (Guayaba, Melocotón,
Lechuga, Berenjena, Caña) y limpiar el pie de texto que algunas imágenes
de hombres heredaron en el borde de la ficha oficial.
Carpeta: `fruti_profesiones/` en el espacio de Muse.

## Oficios nuevos y personajes secundarios (EN GENERACIÓN)
Oficios pedidos después: doctor · policía · maestro · cocinero.
Personajes secundarios fijos de novela: doctor · policía · juez · cura ·
vecina chismosa. Cuando terminen, entran en el mismo catálogo.

## Escenarios — fondos sin personajes (EN GENERACIÓN)
Fondos de novela para montar las escenas: cocina pobre ✓ · cocina de
mansión ✓ · sala pobre ✓ · sala de mansión ✓ · y en camino: calle/barrio,
mercado, playa, oficina, taller mecánico, finca/campo, hospital, iglesia
y bosque de luna llena (ese último sirve también para la Novela de Lobos).
Carpeta: `fruti_escenarios/` en el espacio de Muse.

## Versión niño (y anciano)
TODOS los personajes (Fruti y Lobos) tendrán su versión niño, sin
excepción. Muestra aprobada por el dueño: la Fresa niña — ese es el patrón.
También se agrega versión anciano además de la de niño.
Carpetas: `fruti_ninos/` y `fruti_personajes_ninos/`.

## El PAQUETE — catálogo único para el programa y la web
Toda la biblioteca está catalogada en UN archivo que sirve igual para el
programa de Windows y para la página web:
`biblioteca_fruti/biblioteca.json` (en el espacio de Muse, junto a su
`LEEME-integracion.md` con la estructura destino `~/ChipeoClip/fruti_fichas/`
y los pasos de montaje). Totales al 2026-12-01: 21 fichas base · 63 cuerpos
· 44 pelos · 21 hojas de expresiones · 128 profesiones · 1 video de
movimiento · 5 lobos × 2 fichas · escenarios en generación.
Pendiente del motor: meter a PERA y a las 7 frutas nuevas en `FICHAS_3D`
y `FICHAS_CORTAS` de `fruti_engine.py`, y la bandeja de pedidos remota
(el dueño dicta el guion por el chat y el programa lo genera solo).

## Dónde se genera también
En el programa de Windows y en la página web (con la clave de Pollinations
de cada usuario), usando estas mismas fichas y reglas.
