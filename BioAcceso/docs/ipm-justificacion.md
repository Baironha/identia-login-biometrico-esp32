# Justificación desde la Interacción Persona-Máquina

## Problema

En un comercio pequeño o mediano la caja chica se controla con vales de papel, una firma o un PIN que todos
conocen. Al cierre del día faltan billetes y no hay forma de saber quién los sacó: el vale se perdió, la firma
se imitó o *"fulano lo autorizó"*. El dueño termina desconfiando de todo el equipo, y el empleado honesto no
tiene cómo demostrar que no fue él.

## Usuarios

| Usuario | Qué necesita | Qué le da Identia |
|---|---|---|
| **Cajero / administrador** | Sacar efectivo rápido con la fila esperando, sin trámites | Escribe el monto en el panel, mira la cámara de la terminal y la gaveta se abre sola; no toca la terminal |
| **Supervisor** | Autorizar solo lo que de verdad lo requiere, sin estar pegado a la caja | Se le llama únicamente si el monto supera el umbral o el riesgo es medio |
| **Dueño / administrador** | Saber cuánto hay, quién sacó qué y detectar fraudes | Panel con saldos, alertas explicadas en lenguaje simple, quién verificó cada retiro y la página de análisis |
| **Auditor / contador** | Revisar sin poder cambiar nada | Vista de solo lectura, exportación y verificación del libro inalterable |

## Contexto

Mostrador de un restaurante, una ferretería o una farmacia: ruido, prisa, manos ocupadas, iluminación variable,
varias personas rotando en la misma caja y WiFi del local. Un retiro normal no debería tomar más que contar los
billetes (pocos segundos), y el sistema no puede pedirle al cajero que aprenda algo nuevo.

## Diseño de la interfaz

| Principio de IPM | Cómo se aplica |
|---|---|
| **Modelo mental conocido** | El retiro se pide como cualquier formulario web (monto, concepto, detalle) y se confirma como se desbloquea un teléfono: mirando la cámara. La terminal no tiene teclado: en un sistema biométrico no hace falta tocar nada (más rápido e higiénico). |
| **Visibilidad del estado del sistema** (Nielsen) | La OLED y el panel dicen lo mismo y qué sigue: "Retiro · CRC 15000 · Mire la cámara", ícono de la cara con el giro pedido, anillo de progreso, "Verificando…", "Aprobado · Retire CRC 15000". En reposo la OLED muestra "Terminal lista" y el saldo de la caja. |
| **Retroalimentación multimodal** | Cada resultado se comunica a la vez con **texto**, **color** (LED verde/rojo) y **sonido** (tono ascendente vs. tres pitidos graves). Funciona en ambientes ruidosos y para personas con baja visión. |
| **Fricción proporcional al riesgo** | Consultar no pide nada extra; **retirar dinero sí**: antes de descontar el saldo la terminal verifica el rostro de quien lo pidió (re-autenticación para acciones sensibles). En la terminal, el supervisor aparece solo cuando el monto supera el umbral o el motor de riesgo lo justifica; con riesgo alto se bloquea. La seguridad no castiga el caso común. |
| **Prevención de errores** | Saldo, límite por retiro y límite diario se validan **antes** de pedir el rostro (no se hace mirar la cámara para nada); el giro pedido es claro (flecha animada y cabeza 3D que gira hacia ese lado). |
| **Mensajes de error comprensibles** | En vez de "Error 403" se muestra el motivo: "Excede su límite diario", "Saldo insuficiente en caja", "Su rostro no coincidió. El retiro no se hizo." y siempre se aclara que no se descontó dinero. |
| **Control y libertad del usuario** | **Cancelar** en el panel en cualquier paso, **Reintentar** en el modal de error; cada solicitud vence sola para no dejar la terminal "atrapada" en un estado. |
| **Reconocer antes que recordar** | No hay PIN ni contraseña que recordar o prestar: el rostro es la credencial. |
| **Diseño para el administrador** | Panel con indicadores claros, alertas con explicación en palabras ("Partió un retiro grande en varios pequeños para no pedir supervisor"), detalle del movimiento con su cadena de hash y sus verificaciones faciales; acciones sensibles piden confirmación. |
| **Confianza y transparencia** | Consentimiento explícito antes de enrolar; el empleado honesto gana una prueba objetiva de que él no retiró. |

### Registro y login del panel con el rostro ("tipo huella")

| Principio de IPM | Cómo se aplica |
|---|---|
| **Reconocer antes que recordar** | La pestaña **Datos biométricos** permite entrar al panel sin recordar la contraseña: correo y rostro. |
| **Metáfora conocida** | El registro imita el enrolamiento de una huella en el teléfono: una cabeza 3D que gira hacia el lado pedido y se va llenando de color, etapa por etapa (perfil izquierdo, perfil derecho, de frente); una captura por etapa. |
| **Retroalimentación inmediata y multimodal** | Cada destello del ESP32 da un resultado al instante: el anillo avanza (OLED y panel a la vez) o aparece la corrección exacta en máximo 21 caracteres ("← Gire más", "Acérquese", "Más luz", "Solo una persona"); clic del buzzer por captura, tono doble y ✓ al completar una etapa, LED verde o rojo al final. |
| **Visibilidad del estado** | El panel es un espejo de la terminal: cámara grande con guía ovalada, la cabeza 3D, "Etapa 1 de 3", barra de tiempo y la fila de etapas con ✓. Los cambios se anuncian con `aria-live` para lectores de pantalla. |
| **Control y libertad del usuario** | **Cancelar** en el panel y siempre se puede volver a **Contraseña**; si el navegador niega la cámara hay un mensaje claro y **Reintentar**. El registro termina con un modal de éxito (**Aceptar** → login) o de error (**Reintentar** / **Cancelar**). |
| **Prevención de errores y seguridad visible** | El perfil que se pide se elige al azar (una foto no puede girar), y el aviso fijo "La cámara solo toma imágenes cuando la terminal lo ordena. Las imágenes no se guardan." explica qué pasa con la cámara. El código de 2 dígitos (*number matching*) sigue disponible con `BIOMETRIC_REQUIRE_CODE=1` para terminales con teclado. |
| **Mensajes comprensibles sin revelar datos** | Si el rostro no coincide se dice "No se pudo verificar. Use su contraseña." con botones **Reintentar** y **Usar contraseña**, sin confirmar si el correo existe. |

## Ventajas frente a otras soluciones

| Solución | Desventaja | Identia |
|---|---|---|
| Vale de papel | Se pierde, se altera, se firma por otro | Registro digital sellado en el libro, con la verificación facial enlazada (sin guardar fotos) |
| Firma en un cuaderno | Fácil de imitar, nadie la verifica | El rostro se verifica en el momento con prueba de vida |
| PIN compartido | Todos lo saben; no identifica a nadie | Biometría intransferible: cada retiro tiene un responsable |
| Cámara de seguridad | No está ligada a la transacción; revisar horas de video | Cada verificación facial queda enlazada al movimiento exacto; no se guardan imágenes |
| POS sin biometría | Registra ventas, no quién sacó el efectivo de la gaveta | Control de la gaveta por persona, monto y concepto |

## Uso del ESP32

Pantalla OLED (I2C) con íconos de etapa y anillo de progreso, relé de la gaveta,
LEDs, buzzer (PWM), LED de destello que marca cada captura (en Wokwi la webcam del panel actúa como cámara del ESP32
y solo dispara cuando el ESP32 lo ordena), LED integrado de conexión, **sensor de temperatura interno** (telemetría), **WiFi** con TLS,
aceleración criptográfica (SHA-256/HMAC con mbedTLS) para firmar cada petición y el JPEG, generador
**aleatorio por hardware** para los nonces y sincronización de hora por NTP. La versión física usa la **cámara**
del ESP32-CAM y su LED de flash para iluminar el rostro.

## Preguntas de reflexión (página **Análisis de datos** del panel)

Las respuestas numéricas se calculan en vivo con los movimientos de la base (`/api/analysis/`) y también con
`analisis/analisis_movimientos.py` (gráficos PNG y `resultados.md`):

- **¿Qué aprendieron del comportamiento de los usuarios?** Cuándo se concentra el retiro de efectivo, en qué conceptos, cuánto tarda la verificación y cuántos movimientos se abandonan.
- **¿Qué cambiarían en la interfaz?** Mostrar cuánto le queda del límite diario antes de pedir el rostro y advertir "Requiere supervisor" antes de capturar cuando el monto cae en la zona de fraccionamiento.
- **¿Qué variable fue la más relevante?** La señal de conducta del motor de riesgo que más dinero toca (gráfico "Dinero asociado a cada señal").
- **¿Qué decisiones podrían automatizarse?** Bloqueo temporal del empleado tras alertas repetidas, umbral de doble autorización dinámico y arqueos sorpresa sugeridos.
