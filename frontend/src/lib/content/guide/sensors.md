# Sensors page

Route: `/sensors`. Public.

Sensors are small devices (for example ESP32 boards) that POST JSON readings to
the backend. The page lets you browse their history:

1. Select a sensor.
2. Choose which attributes to plot.
3. Optionally set a **From** / **To** time range. Without a range, the latest
   100 readings are shown.
4. Click **Refresh**.

Each attribute gets its own chart. The time range cannot be in the future, and
**To** must be later than **From**.

<div style="border:2px dashed #64748b; border-radius:8px; padding:1rem; margin:1rem 0; text-align:center; color:#94a3b8;">
  <strong>Screenshot placeholder</strong><br>
  <code>../help-assets/sensors.png</code><br>
  Sensors page with a sensor selected and two attribute charts.
</div>

## Sending sensor data (ESP32)

`POST /sensor` with the shared key in the `X-API-Key` header:

```bash
curl -X POST http://localhost:8000/sensor \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $SENSOR_API_KEY" \
  -d '{"name":"lab-esp32-1","data":{"temperature":23.4,"humidity":41.2}}'
```

Rules:

- `name` is at most 64 characters.
- `data` is a JSON object; each key becomes an attribute you can chart.
- The request body is limited to 1 MB.
- The key must match `SENSOR_API_KEY` in `.env`.

Reading data:

```bash
# Latest 100 readings for one sensor
curl "http://localhost:8000/sensor?name=lab-esp32-1&limit=100"

# Names and attributes currently known
curl http://localhost:8000/sensor/names

# Time range (ISO 8601)
curl "http://localhost:8000/sensor?name=lab-esp32-1&from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z"
```

The read endpoints are public; posting requires the API key. Admins can chart
sensor attributes on the Overview page; see
[Administration](administration.md).
