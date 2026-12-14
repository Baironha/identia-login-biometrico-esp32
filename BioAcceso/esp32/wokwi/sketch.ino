/*
  Identia - Terminal de caja con verificación facial (Proyecto IPM - ULEAD)

  El ESP32 es la terminal junto a la caja de efectivo:
    - Sin teclado: la persona no toca nada. La terminal toma sola las solicitudes del panel.
    - OLED: íconos de la cara (perfil izquierdo, perfil derecho, frente) y un anillo
      que se llena con cada captura válida, como el registro de huella del teléfono.
    - El ESP32 CONTROLA LA CÁMARA: dispara cada captura. En Wokwi la cámara es la webcam
      de la computadora conectada a través del panel web (Wokwi no tiene cámara propia);
      en el hardware real es la cámara del ESP32-S3. Solo cambia triggerCapture().
    - Retiros: se piden en el panel web; la terminal verifica el rostro de quien lo pidió
      y solo entonces el relé abre la gaveta. LEDs y buzzer: retroalimentación inmediata.

  Seguridad: HTTPS validando el certificado raíz + firma HMAC-SHA256 por petición
  (timestamp NTP + nonce aleatorio por hardware). El secreto nunca viaja por la red.
  La terminal no decide quién es la persona: solo captura y envía; decide el backend.
*/

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <time.h>
#include "mbedtls/md.h"
#include "esp_random.h"

void heartbeat(JsonDocument& doc);
struct CaptureResult { bool ok; bool valid; int filled; int required; bool stageDone; String message; };

// ===================== CONFIGURACIÓN =====================
#define WIFI_SSID     "Wokwi-GUEST"
#define WIFI_PASSWORD ""
// URL pública del backend SIN "/" al final:
//   desarrollo: túnel HTTPS (ej. https://xxxx.trycloudflare.com)   producción: https://xxxx.cloudfront.net
#define API_BASE      "https://REEMPLAZAR-URL-DEL-BACKEND"
// Credenciales de la terminal (panel > Terminales > Registrar). El secreto se muestra una sola vez.
#define DEVICE_ID     "REEMPLAZAR-DEVICE-ID"
#define DEVICE_SECRET "REEMPLAZAR-DEVICE-SECRET"
#define FIRMWARE      "identia-2.2.0"
// 1 = validar con el certificado de Amazon (producción). 0 = usar DEV_ROOT_CA (túnel de desarrollo).
#define USE_AMAZON_CA 0

// Certificado raíz de Amazon (CloudFront / AWS). Vigente hasta 2038.
static const char AMAZON_ROOT_CA1[] PROGMEM =
"-----BEGIN CERTIFICATE-----\n"
"MIIDQTCCAimgAwIBAgITBmyfz5m/jAo54vB4ikPmljZbyjANBgkqhkiG9w0BAQsF\n"
"ADA5MQswCQYDVQQGEwJVUzEPMA0GA1UEChMGQW1hem9uMRkwFwYDVQQDExBBbWF6\n"
"b24gUm9vdCBDQSAxMB4XDTE1MDUyNjAwMDAwMFoXDTM4MDExNzAwMDAwMFowOTEL\n"
"MAkGA1UEBhMCVVMxDzANBgNVBAoTBkFtYXpvbjEZMBcGA1UEAxMQQW1hem9uIFJv\n"
"b3QgQ0EgMTCCASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEBALJ4gHHKeNXj\n"
"ca9HgFB0fW7Y14h29Jlo91ghYPl0hAEvrAIthtOgQ3pOsqTQNroBvo3bSMgHFzZM\n"
"9O6II8c+6zf1tRn4SWiw3te5djgdYZ6k/oI2peVKVuRF4fn9tBb6dNqcmzU5L/qw\n"
"IFAGbHrQgLKm+a/sRxmPUDgH3KKHOVj4utWp+UhnMJbulHheb4mjUcAwhmahRWa6\n"
"VOujw5H5SNz/0egwLX0tdHA114gk957EWW67c4cX8jJGKLhD+rcdqsq08p8kDi1L\n"
"93FcXmn/6pUCyziKrlA4b9v7LWIbxcceVOF34GfID5yHI9Y/QCB/IIDEgEw+OyQm\n"
"jgSubJrIqg0CAwEAAaNCMEAwDwYDVR0TAQH/BAUwAwEB/zAOBgNVHQ8BAf8EBAMC\n"
"AYYwHQYDVR0OBBYEFIQYzIU07LwMlJQuCFmcx7IQTgoIMA0GCSqGSIb3DQEBCwUA\n"
"A4IBAQCY8jdaQZChGsV2USggNiMOruYou6r4lK5IpDB/G/wkjUu0yKGX9rbxenDI\n"
"U5PMCCjjmCXPI6T53iHTfIUJrU6adTrCC2qJeHZERxhlbI1Bjjt/msv0tadQ1wUs\n"
"N+gDS63pYaACbvXy8MWy7Vu33PqUXHeeE6V/Uq2V8viTO96LXFvKWlJbYK8U90vv\n"
"o/ufQJVtMVT8QtPHRh8jrdkPSHCa2XV4cdFyQzR1bldZwgJcJmApzyMZFo6IQ6XU\n"
"5MsI+yMRQ+hDKXJioaldXgjUkK642M4UwtBV8ob2xJNDd2ZhwLnoQdeXeGADbkpy\n"
"rqXRfboQnoZsG4q5WTP468SQvvG5\n"
"-----END CERTIFICATE-----\n";

// Certificado RAÍZ del túnel de desarrollo. Obtenerlo con:
//   openssl s_client -connect xxxx.trycloudflare.com:443 -showcerts   (copiar el último certificado)
// Anclas de confianza del túnel cloudflared (*.trycloudflare.com): GTS Root R4 + intermedio WE1.
static const char DEV_ROOT_CA[] PROGMEM =
"-----BEGIN CERTIFICATE-----\n"
"MIICCTCCAY6gAwIBAgINAgPlwGjvYxqccpBQUjAKBggqhkjOPQQDAzBHMQswCQYD\n"
"VQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEUMBIG\n"
"A1UEAxMLR1RTIFJvb3QgUjQwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAwMDAw\n"
"WjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2Vz\n"
"IExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjQwdjAQBgcqhkjOPQIBBgUrgQQAIgNi\n"
"AATzdHOnaItgrkO4NcWBMHtLSZ37wWHO5t5GvWvVYRg1rkDdc/eJkTBa6zzuhXyi\n"
"QHY7qca4R9gq55KRanPpsXI5nymfopjTX15YhmUPoYRlBtHci8nHc8iMai/lxKvR\n"
"HYqjQjBAMA4GA1UdDwEB/wQEAwIBhjAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQW\n"
"BBSATNbrdP9JNqPV2Py1PsVq8JQdjDAKBggqhkjOPQQDAwNpADBmAjEA6ED/g94D\n"
"9J+uHXqnLrmvT/aDHQ4thQEd0dlq7A/Cr8deVl5c1RxYIigL9zC2L7F8AjEA8GE8\n"
"p/SgguMh1YQdc4acLa/KNJvxn7kjNuK8YAOdgLOaVsjh4rsUecrNIdSUtUlD\n"
"-----END CERTIFICATE-----\n"
// + intermedio WE1 (el ESP32 no verifica la firma P-384 de GTS Root R4; con WE1 como ancla sí funciona). Vigente hasta 2029.
"-----BEGIN CERTIFICATE-----\n"
"MIICnzCCAiWgAwIBAgIQf/MZd5csIkp2FV0TttaF4zAKBggqhkjOPQQDAzBHMQsw\n"
"CQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEU\n"
"MBIGA1UEAxMLR1RTIFJvb3QgUjQwHhcNMjMxMjEzMDkwMDAwWhcNMjkwMjIwMTQw\n"
"MDAwWjA7MQswCQYDVQQGEwJVUzEeMBwGA1UEChMVR29vZ2xlIFRydXN0IFNlcnZp\n"
"Y2VzMQwwCgYDVQQDEwNXRTEwWTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAARvzTr+\n"
"Z1dHTCEDhUDCR127WEcPQMFcF4XGGTfn1XzthkubgdnXGhOlCgP4mMTG6J7/EFmP\n"
"LCaY9eYmJbsPAvpWo4H+MIH7MA4GA1UdDwEB/wQEAwIBhjAdBgNVHSUEFjAUBggr\n"
"BgEFBQcDAQYIKwYBBQUHAwIwEgYDVR0TAQH/BAgwBgEB/wIBADAdBgNVHQ4EFgQU\n"
"kHeSNWfE/6jMqeZ72YB5e8yT+TgwHwYDVR0jBBgwFoAUgEzW63T/STaj1dj8tT7F\n"
"avCUHYwwNAYIKwYBBQUHAQEEKDAmMCQGCCsGAQUFBzAChhhodHRwOi8vaS5wa2ku\n"
"Z29vZy9yNC5jcnQwKwYDVR0fBCQwIjAgoB6gHIYaaHR0cDovL2MucGtpLmdvb2cv\n"
"ci9yNC5jcmwwEwYDVR0gBAwwCjAIBgZngQwBAgEwCgYIKoZIzj0EAwMDaAAwZQIx\n"
"AOcCq1HW90OVznX+0RGU1cxAQXomvtgM8zItPZCuFQ8jSBJSjz5keROv9aYsAm5V\n"
"sQIwJonMaAFi54mrfhfoFNZEfuNMSQ6/bIBiNLiyoX46FohQvKeIoJ99cx7sUkFN\n"
"7uJW\n"
"-----END CERTIFICATE-----\n";

// Íconos 30x30 (ancho de fila 32 bits) generados por tools/make_icons.py
static const uint8_t ICON_FRONT[] PROGMEM = {0x00,0x00,0x00,0x00,0x00,0x0F,0xC0,0x00,0x00,0x3F,0xF0,0x00,0x00,0x70,0x38,0x00,0x00,0xE0,0x1C,0x00,0x01,0x80,0x06,0x00,0x03,0x80,0x07,0x00,0x03,0x00,0x03,0x00,0x06,0x00,0x01,0x80,0x06,0x00,0x01,0x80,0x06,0x30,0x31,0x80,0x0C,0x78,0x78,0xC0,0x0C,0x78,0x78,0xC0,0x0C,0x31,0x30,0xC0,0x0C,0x01,0x00,0xC0,0x0C,0x01,0x00,0xC0,0x0C,0x01,0x00,0xC0,0x0C,0x01,0x00,0xC0,0x0C,0x01,0x00,0xC0,0x06,0x06,0x01,0x80,0x06,0x00,0x01,0x80,0x06,0x00,0x01,0x80,0x03,0x10,0x13,0x00,0x03,0x88,0x27,0x00,0x01,0x87,0xC6,0x00,0x00,0xE0,0x1C,0x00,0x00,0x70,0x38,0x00,0x00,0x3F,0xF0,0x00,0x00,0x0F,0xC0,0x00,0x00,0x00,0x00,0x00};
static const uint8_t ICON_LEFT[] PROGMEM = {0x00,0x00,0x20,0x00,0x00,0x01,0xF8,0x00,0x00,0x1E,0x0C,0x00,0x00,0x38,0x03,0x00,0x00,0x30,0x01,0xC0,0x00,0x70,0x00,0xC0,0x00,0x60,0x00,0xC0,0x00,0xE0,0x00,0x60,0x00,0xC0,0x00,0x60,0x00,0xD0,0x00,0x60,0x00,0xB8,0x00,0x60,0x01,0x90,0x0C,0x30,0x03,0x80,0x02,0x30,0x07,0x00,0x01,0x30,0x0E,0x00,0x01,0x30,0x1C,0x00,0x01,0x30,0x18,0x00,0x01,0x20,0x1C,0x00,0x01,0x60,0x07,0x80,0x02,0x60,0x01,0x80,0x0C,0x60,0x01,0x80,0x00,0x60,0x01,0x80,0x00,0xE0,0x01,0xE0,0x01,0xC0,0x00,0x60,0x03,0x80,0x00,0xC0,0x07,0x00,0x00,0xC0,0x06,0x00,0x00,0xE0,0x0C,0x00,0x00,0x78,0x08,0x00,0x00,0x1F,0xF8,0x00,0x00,0x0F,0xF8,0x00};
static const uint8_t ICON_RIGHT[] PROGMEM = {0x00,0x10,0x00,0x00,0x00,0x7E,0x00,0x00,0x00,0xC1,0xE0,0x00,0x03,0x00,0x70,0x00,0x0E,0x00,0x30,0x00,0x0C,0x00,0x38,0x00,0x0C,0x00,0x18,0x00,0x18,0x00,0x1C,0x00,0x18,0x00,0x0C,0x00,0x18,0x00,0x2C,0x00,0x18,0x00,0x74,0x00,0x30,0xC0,0x26,0x00,0x31,0x00,0x07,0x00,0x32,0x00,0x03,0x80,0x32,0x00,0x01,0xC0,0x32,0x00,0x00,0xE0,0x12,0x00,0x00,0x60,0x1A,0x00,0x00,0xE0,0x19,0x00,0x07,0x80,0x18,0xC0,0x06,0x00,0x18,0x00,0x06,0x00,0x1C,0x00,0x06,0x00,0x0E,0x00,0x1E,0x00,0x07,0x00,0x18,0x00,0x03,0x80,0x0C,0x00,0x01,0x80,0x0C,0x00,0x00,0xC0,0x1C,0x00,0x00,0x40,0x78,0x00,0x00,0x7F,0xE0,0x00,0x00,0x7F,0xC0,0x00};

// ===================== PINES =====================
const int PIN_RELAY = 26, PIN_LED_OK = 25, PIN_LED_ERR = 33, PIN_BUZZER = 14, PIN_FLASH = 2;
Adafruit_SSD1306 oled(128, 64, &Wire, -1);

const unsigned long HEARTBEAT_MS = 60000, POLL_MS = 700, CAPTURE_GAP_MS = 250;

String cashBoxName = "Caja", cashBalance = "-";
unsigned long lastHeartbeat = 0, lastPoll = 0;

// ===================== PANTALLA =====================
void header(const String& t) {
  oled.setTextSize(1); oled.setTextColor(SSD1306_WHITE);
  oled.setCursor(0, 0); oled.print(t);
  oled.drawFastHLine(0, 9, 128, SSD1306_WHITE);
}

void textScreen(const String& title, const String& l1, const String& l2 = "", const String& l3 = "") {
  oled.clearDisplay(); header(title);
  oled.setCursor(0, 16); oled.println(l1);
  oled.setCursor(0, 32); oled.println(l2);
  oled.setCursor(0, 48); oled.println(l3);
  oled.display();
}

void bigTextScreen(const String& title, const String& big, const String& hint) {
  oled.clearDisplay(); header(title);
  oled.setTextSize(2); oled.setCursor(0, 20); oled.println(big);
  oled.setTextSize(1); oled.setCursor(0, 52); oled.println(hint);
  oled.display();
}

// Anillo de progreso (como la huella del teléfono): centro (32,37), radios 20-25
void drawProgressRing(int filled, int total) {
  const int cx = 32, cy = 37, rIn = 20, rOut = 25;
  if (total < 1) total = 1;
  float segSpan = 360.0 / total, gap = 6.0;
  for (int s = 0; s < total; s++) {
    float a0 = s * segSpan + gap / 2 - 90, a1 = (s + 1) * segSpan - gap / 2 - 90;
    for (float a = a0; a <= a1; a += 2.0) {
      float r = a * DEG_TO_RAD;
      int xo = cx + rOut * cos(r), yo = cy + rOut * sin(r);
      if (s < filled) {
        int xi = cx + rIn * cos(r), yi = cy + rIn * sin(r);
        oled.drawLine(xi, yi, xo, yo, SSD1306_WHITE);
      } else {
        oled.drawPixel(xo, yo, SSD1306_WHITE);
        oled.drawPixel(cx + rIn * cos(r), cy + rIn * sin(r), SSD1306_WHITE);
      }
    }
  }
}

const uint8_t* iconFor(const String& stage) {
  if (stage == "left_profile") return ICON_LEFT;
  if (stage == "right_profile") return ICON_RIGHT;
  return ICON_FRONT;
}

String instructionFor(const String& stage) {
  if (stage == "left_profile") return "Gire su cara a la IZQUIERDA";
  if (stage == "right_profile") return "Gire su cara a la DERECHA";
  return "Mire de FRENTE";
}

void stageScreen(const String& title, const String& stage, int filled, int total, const String& msg, bool done = false) {
  oled.clearDisplay(); header(title);
  drawProgressRing(filled, total);
  oled.drawBitmap(17, 22, iconFor(stage), 30, 30, SSD1306_WHITE);
  oled.setTextSize(1);
  // Texto a la derecha del anillo (con salto de línea manual)
  String m = done ? String("Listo!") : msg;
  int x = 62, y = 14, col = 0;
  oled.setCursor(x, y);
  for (unsigned i = 0; i < m.length(); i++) {
    char c = m[i];
    if (c == ' ' && col >= 7) { y += 10; col = 0; oled.setCursor(x, y); continue; }
    oled.print(c); col++;
    if (col >= 11) { y += 10; col = 0; oled.setCursor(x, y); }
  }
  oled.setCursor(x, 56); oled.print(filled); oled.print("/"); oled.print(total);
  oled.display();
}

void idleScreen() {
  textScreen("Identia - " + cashBoxName, "Saldo: CRC " + cashBalance, "Terminal lista", "Inicie desde el panel");
}

void beep(int times, int freq, int ms) { for (int i = 0; i < times; i++) { tone(PIN_BUZZER, freq, ms); delay(ms + 70); } }
void click() { tone(PIN_BUZZER, 2200, 25); }
void flash() { digitalWrite(PIN_FLASH, HIGH); delay(80); digitalWrite(PIN_FLASH, LOW); }
void resetLeds() { digitalWrite(PIN_LED_OK, LOW); digitalWrite(PIN_LED_ERR, LOW); digitalWrite(PIN_RELAY, LOW); }

// ===================== CRIPTOGRAFÍA =====================
String toHex(const uint8_t* b, size_t n) {
  static const char* h = "0123456789abcdef"; String o; o.reserve(n * 2);
  for (size_t i = 0; i < n; i++) { o += h[b[i] >> 4]; o += h[b[i] & 15]; }
  return o;
}
String sha256Hex(const String& d) {
  uint8_t o[32];
  mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), (const uint8_t*)d.c_str(), d.length(), o);
  return toHex(o, 32);
}
String hmacHex(const String& msg) {
  uint8_t o[32];
  mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), (const uint8_t*)DEVICE_SECRET, strlen(DEVICE_SECRET),
                  (const uint8_t*)msg.c_str(), msg.length(), o);
  return toHex(o, 32);
}
// Nonce único: en Wokwi el generador aleatorio repite la misma secuencia en cada arranque,
// así que se combina con la hora (NTP) y un contador para que el backend nunca lo vea repetido.
String nonceHex() {
  static uint32_t counter = 0;
  uint8_t r[8]; esp_fill_random(r, 8);
  return toHex(r, 8) + String((unsigned long)time(nullptr), HEX) + String(micros() & 0xFFFF, HEX) + String(++counter, HEX);
}

// Firma: HMAC(secret, MÉTODO \n RUTA \n timestamp \n nonce \n sha256(cuerpo))  — rutas sin query string
// Conexión TLS persistente (keep-alive): el apretón de manos TLS es lo más lento en la simulación,
// así que se hace una vez y se reutiliza en cada consulta. Si la conexión se cae, se abre otra sola.
WiFiClientSecure tls;
HTTPClient http;
bool tlsReady = false;
unsigned long lastRttMs = 0;  // cuánto tardó la última consulta (se reporta para el análisis)

int api(const char* method, const String& path, const String& body, JsonDocument& out, int timeoutMs = 10000) {
  if (WiFi.status() != WL_CONNECTED) return -1;
  if (!tlsReady) { tls.setCACert(USE_AMAZON_CA ? AMAZON_ROOT_CA1 : DEV_ROOT_CA); tlsReady = true; }
  String ts = String((unsigned long)time(nullptr)), nonce = nonceHex();
  String sig = hmacHex(String(method) + "\n" + path + "\n" + ts + "\n" + nonce + "\n" + sha256Hex(body));
  tls.setTimeout((timeoutMs + 999) / 1000);  // segundos (lectura TLS)
  http.setReuse(true);
  http.setConnectTimeout(8000);
  http.setTimeout(timeoutMs);
  if (!http.begin(tls, String(API_BASE) + path)) return -1;
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Id", DEVICE_ID);
  http.addHeader("X-Timestamp", ts);
  http.addHeader("X-Nonce", nonce);
  http.addHeader("X-Signature", sig);
  unsigned long t0 = millis();
  int code = strcmp(method, "GET") == 0 ? http.GET() : http.POST(body);
  // 204 (sin solicitud) y respuestas sin cuerpo: no leer, si no HTTPClient espera hasta el timeout.
  String resp = (code > 0 && code != 204 && http.getSize() != 0) ? http.getString() : "";
  http.end();
  out.clear();
  if (resp.length()) deserializeJson(out, resp);
  if (code > 0) lastRttMs = millis() - t0;
  Serial.printf("%s %s -> %d (%lu ms)\n", method, path.c_str(), code, millis() - t0);
  if (code == 401) Serial.printf("  401: %s\n", (const char*)(out["detail"] | "sin detalle"));
  if (code < 0) {
    char e[120]; tls.lastError(e, sizeof(e));
    Serial.printf("  TLS/red: %s (%s)\n", e, http.errorToString(code).c_str());
    tls.stop();  // la próxima consulta abre una conexión nueva
  }
  return code;
}

// ===================== CÁMARA =====================

// El ESP32 ordena la captura. Wokwi: la webcam del panel toma el cuadro cuando llega la orden
// (el backend espera hasta 3 s). Hardware real: aquí se llamaría a esp_camera_fb_get() y se
// enviaría el JPEG firmado a .../frame/. El resto del firmware no cambia.
CaptureResult triggerCapture(const String& capturePath, const String& extraJson, const String& stage, int seq) {
  CaptureResult r = {false, false, 0, 1, false, ""};
  flash(); click();
  JsonDocument doc;
  String body = "{\"stage\":\"" + stage + "\",\"seq\":" + String(seq) + ",\"rtt_ms\":" + String(lastRttMs) + extraJson + "}";
  int code = api("POST", capturePath, body, doc, 12000);  // long-poll 3 s + análisis + TLS en simulación
  if (code != 200) { r.message = code == 401 ? "Terminal no autorizada" : "Camara no disponible"; return r; }
  r.ok = true;
  r.valid = doc["valid"] | false;
  r.filled = doc["filled"] | 0;
  r.required = doc["required"] | 4;
  r.stageDone = doc["stage_done"] | false;
  r.message = doc["message"] | "";
  return r;
}

// Recorre las etapas (ej. ["left_profile","right_profile","front"]) llenando el anillo de cada una.
// Devuelve false si se canceló o la cámara no respondió.
bool runStages(const String& title, JsonArrayConst stages, const String& capturePath, const String& extraJson) {
  int idx = 0, n = stages.size();
  for (JsonVariantConst v : stages) {
    String stage = v.as<String>(); idx++;
    String t = title + " " + String(idx) + "/" + String(n);
    int filled = 0, required = 1, seq = 0, failures = 0;
    stageScreen(t, stage, 0, required, instructionFor(stage));
    beep(1, 900, 60);
    delay(900);
    while (true) {
      CaptureResult r = triggerCapture(capturePath, extraJson, stage, ++seq);
      if (!r.ok) {
        if (++failures >= 5) { textScreen(title, "Conecte la camara", "en el panel web"); digitalWrite(PIN_LED_ERR, HIGH); beep(3, 300, 150); return false; }
        stageScreen(t, stage, filled, required, r.message);
      } else {
        failures = 0;
        required = r.required; filled = r.filled;
        stageScreen(t, stage, filled, required, r.valid ? instructionFor(stage) : r.message);
        if (r.valid) click();
        if (r.stageDone || filled >= required) {
          stageScreen(t, stage, required, required, "", true);
          beep(2, 1600, 70);
          delay(700);
          break;
        }
      }
      delay(CAPTURE_GAP_MS);
    }
  }
  return true;
}

void showResult(bool ok, const String& line1, const String& line2) {
  resetLeds();
  if (ok) { digitalWrite(PIN_LED_OK, HIGH); beep(1, 1200, 120); beep(1, 1600, 160); }
  else    { digitalWrite(PIN_LED_ERR, HIGH); beep(3, 300, 180); }
  textScreen(ok ? "Aprobado" : "Rechazado", line1, line2);
}

// ===================== FLUJO: SOLICITUDES DEL PANEL =====================
// Login, registro, enrolamiento y retiro de caja chica. El retiro se pide en el panel web
// (monto y concepto) y aquí solo se ejecuta si el rostro de quien lo pidió coincide (1:1):
// entonces el backend descuenta el saldo, lo sella en el libro y la terminal abre la gaveta.
void biometricFlow(JsonDocument& req) {
  String id = req["request_id"].as<String>();
  String purpose = req["purpose"] | "login";
  String path = "/api/terminal/biometric-login/" + id + "/";
  bool withdraw = purpose == "withdraw";
  String amount = req["amount"] | "";
  String title = purpose == "register" ? "Registro" : (purpose == "enroll" ? "Enrolar" : (withdraw ? "Retiro" : "Acceso"));

  // 1) Sin teclado: la solicitud ya viene confirmada por el backend al tomarla la terminal.
  //    La seguridad está en la comparación 1:1 del rostro y en el perfil elegido al azar.
  digitalWrite(PIN_FLASH, HIGH); beep(2, 1400, 80);
  if (withdraw) bigTextScreen("Retiro", "CRC " + amount, "Mire la camara");
  else bigTextScreen(title, "Mire la", "camara");
  delay(700);
  digitalWrite(PIN_FLASH, LOW);

  // 2) Capturas guiadas por etapas
  JsonDocument stagesDoc; stagesDoc.set(req["steps"]);
  if (!runStages(title, stagesDoc.as<JsonArrayConst>(), path + "capture/", "")) { delay(2000); resetLeds(); idleScreen(); return; }

  // 3) Resultado
  JsonDocument st;
  textScreen(title, "Verificando...");
  for (int i = 0; i < 10; i++) {
    api("GET", path, "", st);
    String s = st["status"] | "";
    if (s == "approved" || s == "registered_pending" || s == "rejected" || s == "expired") break;
    delay(800);
  }
  String status = st["status"] | "";
  if (status == "approved" && withdraw && (st["open_drawer"] | false)) {
    showResult(true, "Retire CRC " + amount, st["name"] | "");
    digitalWrite(PIN_RELAY, HIGH);  // abre la gaveta 5 s
    delay(5000);
    resetLeds();
    JsonDocument hb; heartbeat(hb);  // saldo actualizado en la pantalla
    idleScreen();
    return;
  }
  if (status == "approved") showResult(true, purpose == "login" ? "Acceso concedido" : "Rostro guardado", st["name"] | "");
  else if (status == "registered_pending") showResult(true, "Registro completo", "Espere aprobacion");
  else showResult(false, st["message"] | "No verificado", "");
  delay(3500);
  resetLeds();
  idleScreen();
}

// ===================== HEARTBEAT =====================
void heartbeat(JsonDocument& doc) {
  // Telemetría para el análisis: señal WiFi, temperatura interna, memoria libre, tiempo encendido y latencia
  String body = "{\"rssi\":" + String(WiFi.RSSI()) + ",\"temperature\":" + String(temperatureRead(), 1) +
                ",\"free_heap\":" + String(ESP.getFreeHeap()) + ",\"uptime_s\":" + String(millis() / 1000) +
                ",\"rtt_ms\":" + String(lastRttMs) + ",\"firmware\":\"" FIRMWARE "\"}";
  if (api("POST", "/api/terminal/heartbeat/", body, doc) == 200) {
    cashBoxName = doc["cash_box"]["name"] | cashBoxName.c_str();
    cashBalance = doc["cash_box"]["balance"] | cashBalance.c_str();
  }
}

// ===================== WIFI =====================
// El WiFi de Wokwi ("Wokwi-GUEST") no está en la computadora: el navegador abre una conexión a
// netwi.wokwi.com y por ahí pasa todo el tráfico del ESP32. A veces esa conexión tarda o se corta,
// y entonces el DHCP no responde. Por eso se reintenta con paciencia y, ya conectado, se comprueba
// que de verdad haya internet (hora NTP); si no, se vuelve a conectar.
void connectWiFi() {
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  for (int attempt = 1; WiFi.status() != WL_CONNECTED; attempt++) {
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD, 6);
    WiFi.setSleep(false);  // sin ahorro de energía: no se pierden respuestas de la red simulada
    Serial.printf("WiFi intento %d", attempt);
    textScreen("Identia", "Conectando WiFi...", "Intento " + String(attempt));
    for (unsigned long t0 = millis(); WiFi.status() != WL_CONNECTED && millis() - t0 < 8000; ) { delay(250); Serial.print("."); }
    Serial.println();
    if (WiFi.status() != WL_CONNECTED) { WiFi.disconnect(true); delay(500); }
  }
  Serial.printf("WiFi OK, IP %s\n", WiFi.localIP().toString().c_str());
}

// Hora por NTP (necesaria para firmar las peticiones). Si no llega en 20 s, se reconecta el WiFi.
void syncTime() {
  textScreen("Identia", "Sincronizando hora...");
  while (true) {
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    for (unsigned long t0 = millis(); millis() - t0 < 20000; delay(200)) {
      if (time(nullptr) > 1700000000) { Serial.println("Hora OK"); return; }
    }
    Serial.println("Sin internet todavía: reconectando WiFi");
    WiFi.disconnect(true); delay(500);
    connectWiFi();
  }
}

// ===================== SETUP / LOOP =====================
void setup() {
  Serial.begin(115200);
  pinMode(PIN_RELAY, OUTPUT); pinMode(PIN_LED_OK, OUTPUT); pinMode(PIN_LED_ERR, OUTPUT); pinMode(PIN_FLASH, OUTPUT);
  resetLeds();
  Wire.begin(21, 22);
  oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  textScreen("Identia", "Conectando WiFi...");
  connectWiFi();
  syncTime();
  JsonDocument hb; heartbeat(hb);
  lastHeartbeat = millis();
  // Muestra los íconos al arrancar (prueba visual de la OLED)
  stageScreen("Identia", "left_profile", 3, 8, "Terminal lista");
  delay(1500);
  idleScreen();
}

void loop() {
  unsigned long now = millis();

  // Si se cayó la red simulada, reconectar antes de seguir consultando
  if (WiFi.status() != WL_CONNECTED) { connectWiFi(); idleScreen(); }

  // ¿El panel pidió un login, registro o retiro? (Wokwi no recibe conexiones: consultamos)
  if (now - lastPoll > POLL_MS) {
    lastPoll = now;
    JsonDocument req;
    if (api("GET", "/api/terminal/biometric-login/next/", "", req, 5000) == 200 && req["request_id"].is<const char*>()) {
      biometricFlow(req);
      lastPoll = millis();
    }
  }

  if (now - lastHeartbeat > HEARTBEAT_MS) {
    JsonDocument hb; heartbeat(hb);
    lastHeartbeat = millis();
    idleScreen();
  }
  delay(20);
}
