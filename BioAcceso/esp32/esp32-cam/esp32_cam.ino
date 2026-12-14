/*
  Identia - Versión física con ESP32-CAM (AI-Thinker)
  Proyecto IPM - ULEAD

  Aquí la cámara real captura el rostro (esp_camera_fb_get) y lo envía firmado
  (HMAC-SHA256) por HTTPS. El ESP32-CAM tiene pocos pines libres, por eso:
    - Botón (GPIO 13 a GND): solicita un retiro del monto fijo FIXED_AMOUNT.
      Si el movimiento espera al supervisor, la siguiente pulsación captura su rostro.
    - Monitor serie (115200): escriba "monto,categoria" (ej. "15000,petty")
      para un monto distinto; "#" captura de nuevo y "*" cancela.
    - Relé (GPIO 12): abre la gaveta 5 s si el retiro se aprueba.
    - LED flash (GPIO 4): ilumina el rostro al tomar la foto.

  Placa en Arduino IDE: "AI Thinker ESP32-CAM". Librería: ArduinoJson.
  Usa la misma API y el mismo esquema de firma que la versión de Wokwi.
*/
#include "esp_camera.h"
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <time.h>
#include "mbedtls/md.h"
#include "esp_random.h"
#include "amazon_root_ca.h"

#define WIFI_SSID     "TU_RED"
#define WIFI_PASSWORD "TU_CLAVE"
#define API_BASE      "https://REEMPLAZAR.cloudfront.net"
#define DEVICE_ID     "REEMPLAZAR-DEVICE-ID"
#define DEVICE_SECRET "REEMPLAZAR-DEVICE-SECRET"
#define FIRMWARE      "identia-cam-2.0.0"
#define FIXED_AMOUNT  "10000.00"
#define FIXED_CATEGORY "petty"

const int PIN_BUTTON = 13, PIN_RELAY = 12, PIN_FLASH = 4;
const unsigned long HEARTBEAT_MS = 60000;

// Pines de cámara AI-Thinker
#define PWDN_GPIO_NUM 32
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 0
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27
#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 21
#define Y4_GPIO_NUM 19
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 5
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

String movementId, nextStep;
unsigned long movementDeadline = 0, lastHeartbeat = 0;

String toHex(const uint8_t* b, size_t n) {
  static const char* h = "0123456789abcdef";
  String o; o.reserve(n * 2);
  for (size_t i = 0; i < n; i++) { o += h[b[i] >> 4]; o += h[b[i] & 15]; }
  return o;
}
String sha256HexBytes(const uint8_t* d, size_t n) {
  uint8_t o[32];
  mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), d, n, o);
  return toHex(o, 32);
}
String hmacHex(const String& msg) {
  uint8_t o[32];
  mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), (const uint8_t*)DEVICE_SECRET, strlen(DEVICE_SECRET),
                  (const uint8_t*)msg.c_str(), msg.length(), o);
  return toHex(o, 32);
}

// Firma: HMAC(secret, POST \n RUTA_CON_QUERY \n timestamp \n nonce \n sha256(cuerpo))
int signedPostBinary(const String& path, const uint8_t* body, size_t len, const char* ctype, String& resp) {
  uint8_t r[16]; esp_fill_random(r, 16);
  String ts = String((unsigned long)time(nullptr)), nonce = toHex(r, 16);
  String sig = hmacHex("POST\n" + path + "\n" + ts + "\n" + nonce + "\n" + sha256HexBytes(body, len));
  WiFiClientSecure c; c.setCACert(AMAZON_ROOT_CA1);
  HTTPClient http; http.setTimeout(15000);
  http.begin(c, String(API_BASE) + path);
  http.addHeader("Content-Type", ctype);
  http.addHeader("X-Device-Id", DEVICE_ID);
  http.addHeader("X-Timestamp", ts);
  http.addHeader("X-Nonce", nonce);
  http.addHeader("X-Signature", sig);
  http.addHeader("X-Capture-Source", "esp32_cam");
  int code = http.POST((uint8_t*)body, len);
  resp = http.getString();
  http.end();
  Serial.printf("POST %s -> %d\n", path.c_str(), code);
  return code;
}

int signedPostJson(const String& path, const String& body, String& resp) {
  return signedPostBinary(path, (const uint8_t*)body.c_str(), body.length(), "application/json", resp);
}

bool initCamera() {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0; c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM; c.pin_d1 = Y3_GPIO_NUM; c.pin_d2 = Y4_GPIO_NUM; c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM; c.pin_d5 = Y7_GPIO_NUM; c.pin_d6 = Y8_GPIO_NUM; c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM; c.pin_pclk = PCLK_GPIO_NUM; c.pin_vsync = VSYNC_GPIO_NUM; c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM; c.pin_sccb_scl = SIOC_GPIO_NUM; c.pin_pwdn = PWDN_GPIO_NUM; c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000; c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = FRAMESIZE_VGA; c.jpeg_quality = 12; c.fb_count = 1;
  return esp_camera_init(&c) == ESP_OK;
}

void resetMovement() { movementId = ""; nextStep = ""; }

void handleResponse(int code, const String& resp) {
  JsonDocument doc;
  if (code <= 0 || deserializeJson(doc, resp)) { Serial.println("Sin conexion con la nube"); resetMovement(); return; }
  String status = doc["status"] | "";
  Serial.printf("Estado: %s - %s\n", status.c_str(), (const char*)(doc["message"] | ""));
  if (status == "approved") {
    Serial.println("Autorizado: retire el efectivo");
    digitalWrite(PIN_RELAY, HIGH);
    delay(5000);
    digitalWrite(PIN_RELAY, LOW);
    resetMovement();
  } else if (status == "pending_approver") {
    nextStep = "approver";
    Serial.println("Supervisor: mire la camara y pulse el boton (o '#')");
  } else if (status == "pending_requester") {
    nextStep = "requester";
    Serial.println("Reintente: pulse el boton (o '#') para otra foto");
  } else {
    resetMovement();
  }
}

// Captura el rostro real con flash y lo envía para el paso pendiente.
void captureAndSend() {
  Serial.println("Mire a la camara...");
  digitalWrite(PIN_FLASH, HIGH);
  delay(1500);
  camera_fb_t* fb = esp_camera_fb_get();  // descarta un cuadro viejo
  if (fb) esp_camera_fb_return(fb);
  fb = esp_camera_fb_get();
  digitalWrite(PIN_FLASH, LOW);
  if (!fb) { Serial.println("Error de camara"); return; }
  String resp;
  int code = signedPostBinary("/api/terminal/movements/" + movementId + "/face/?step=" + nextStep,
                              fb->buf, fb->len, "image/jpeg", resp);
  esp_camera_fb_return(fb);
  handleResponse(code == 409 ? 200 : code, resp);
}

void createMovement(const String& amount, const String& category) {
  JsonDocument doc;
  doc["amount"] = amount;
  doc["category"] = category;
  String body, resp;
  serializeJson(doc, body);
  int code = signedPostJson("/api/terminal/movements/", body, resp);
  if (code != 201) { Serial.printf("No se pudo crear el retiro (%d): %s\n", code, resp.c_str()); return; }
  JsonDocument out;
  deserializeJson(out, resp);
  if (out["status"] != "pending_requester") { handleResponse(200, resp); return; }
  movementId = out["id"].as<String>();
  nextStep = "requester";
  movementDeadline = millis() + (unsigned long)(out["expires_in"] | 90) * 1000UL;
  Serial.printf("Gesto pedido: %s\n", (const char*)(out["challenge"] | "Mire de frente"));
  captureAndSend();
}

void cancelMovement() {
  if (!movementId.length()) return;
  String resp;
  signedPostJson("/api/terminal/movements/" + movementId + "/cancel/", "{}", resp);
  Serial.println("Movimiento cancelado");
  resetMovement();
}

void heartbeat() {
  JsonDocument doc;
  doc["rssi"] = WiFi.RSSI();
  doc["temperature"] = temperatureRead();
  doc["firmware"] = FIRMWARE;
  String body, resp;
  serializeJson(doc, body);
  signedPostJson("/api/terminal/heartbeat/", body, resp);
}

// Monto y categoría por UART: "15000,petty"
void readSerial() {
  if (!Serial.available()) return;
  String line = Serial.readStringUntil('\n');
  line.trim();
  if (line == "*") { cancelMovement(); return; }
  if (line == "#") { if (movementId.length()) captureAndSend(); return; }
  if (movementId.length()) { Serial.println("Ya hay un movimiento abierto ('*' cancela)"); return; }
  int comma = line.indexOf(',');
  String amount = comma > 0 ? line.substring(0, comma) : line;
  String category = comma > 0 ? line.substring(comma + 1) : FIXED_CATEGORY;
  if (amount.toInt() <= 0) { Serial.println("Formato: monto,categoria (ej. 15000,petty)"); return; }
  createMovement(String(amount.toInt()) + ".00", category);
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_BUTTON, INPUT_PULLUP); pinMode(PIN_RELAY, OUTPUT); pinMode(PIN_FLASH, OUTPUT);
  if (!initCamera()) { Serial.println("Error de camara"); while (true) delay(1000); }
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  while (WiFi.status() != WL_CONNECTED) delay(300);
  configTime(0, 0, "pool.ntp.org");
  while (time(nullptr) < 1700000000) delay(200);
  heartbeat();
  lastHeartbeat = millis();
  Serial.println("Identia listo: pulse el boton o escriba monto,categoria");
}

void loop() {
  readSerial();
  if (digitalRead(PIN_BUTTON) == LOW) {
    delay(30);
    while (digitalRead(PIN_BUTTON) == LOW) delay(10);
    if (movementId.length()) captureAndSend();
    else createMovement(FIXED_AMOUNT, FIXED_CATEGORY);
  }
  if (movementId.length() && millis() > movementDeadline) {
    Serial.println("Tiempo agotado: movimiento expirado");
    resetMovement();
  }
  if (!movementId.length() && millis() - lastHeartbeat > HEARTBEAT_MS) {
    heartbeat();
    lastHeartbeat = millis();
  }
  delay(20);
}
