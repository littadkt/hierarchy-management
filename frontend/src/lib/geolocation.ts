export interface GeoCoordinates {
  latitude: number | null;
  longitude: number | null;
  accuracy: number | null;
  altitude?: number | null;
  speed?: number | null;
  isMockLocation?: boolean;
  mockReason?: string | null;
  geoError?: string | null;
  geoErrorCode?: number | null;
}

/**
 * Detect common browser/extension/device mock-location tampering.
 */
function detectLocationTampering(): string | null {
  if (typeof window === "undefined" || !("geolocation" in navigator)) return null;
  try {
    const geo = navigator.geolocation;
    if (Object.prototype.hasOwnProperty.call(geo, "getCurrentPosition")) {
      return "Geolocation API overridden on navigator.geolocation";
    }
    const fnStr = Function.prototype.toString.call(geo.getCurrentPosition);
    if (!fnStr.includes("[native code]")) {
      return "Non-native geolocation implementation detected";
    }
  } catch {
    // Ignore inspection errors
  }
  return null;
}

function formatGeoError(err: GeolocationPositionError): string {
  if (typeof window !== "undefined" && window.isSecureContext === false) {
    return "Location access is blocked by the browser because the site is not loaded over HTTPS.";
  }
  if (err.code === 1) {
    return "Location permission denied. On iPhone: open Settings → Privacy & Security → Location Services → Safari Websites, set to 'While Using the App', then reload.";
  }
  if (err.code === 2) {
    return "Location unavailable. Please make sure Location Services is turned ON in your device settings.";
  }
  if (err.code === 3) {
    return "Location request timed out. Please ensure GPS/Location is ON and try again.";
  }
  return err.message || "Could not obtain GPS location.";
}

/**
 * Capture current device GPS coordinates using the HTML5 Geolocation API.
 * Retries with standard accuracy if high-accuracy times out (common on iOS Safari cellular/SIM).
 */
export async function getBrowserLocation(): Promise<GeoCoordinates> {
  if (typeof window === "undefined" || !("geolocation" in navigator)) {
    return {
      latitude: null,
      longitude: null,
      accuracy: null,
      isMockLocation: false,
      geoError: "Geolocation is not supported by this browser.",
    };
  }

  if (window.isSecureContext === false) {
    return {
      latitude: null,
      longitude: null,
      accuracy: null,
      isMockLocation: false,
      geoError: "Location access is blocked because the site is not using HTTPS (secure origin required by iOS/mobile browsers).",
    };
  }

  const tamperReason = detectLocationTampering();

  const requestPos = (options: PositionOptions): Promise<GeolocationPosition> =>
    new Promise((resolve, reject) => {
      navigator.geolocation.getCurrentPosition(resolve, reject, options);
    });

  const buildResult = (pos: GeolocationPosition): GeoCoordinates => {
    const coordsAny = pos.coords as any;
    const posAny = pos as any;
    let isMock = Boolean(tamperReason || posAny.mocked || coordsAny.mocked);
    let reason: string | null = tamperReason;

    if (!reason && (posAny.mocked || coordsAny.mocked)) {
      reason = "Device reported mocked GPS provider";
    }
    if (!reason && (pos.coords.accuracy <= 0 || (pos.coords.speed != null && pos.coords.speed > 150))) {
      isMock = true;
      reason = "Synthetic GPS accuracy or unrealistic speed detected";
    }

    return {
      latitude: pos.coords.latitude,
      longitude: pos.coords.longitude,
      accuracy: pos.coords.accuracy,
      altitude: pos.coords.altitude,
      speed: pos.coords.speed,
      isMockLocation: isMock,
      mockReason: reason,
    };
  };

  try {
    const pos = await requestPos({
      enableHighAccuracy: true,
      timeout: 10000,
      maximumAge: 0,
    });
    return buildResult(pos);
  } catch (err: any) {
    // On iOS Safari / cellular, high-accuracy GPS can time out; fall back to network/cell location
    if (err && (err.code === 2 || err.code === 3)) {
      try {
        const fallbackPos = await requestPos({
          enableHighAccuracy: false,
          timeout: 10000,
          maximumAge: 60000,
        });
        return buildResult(fallbackPos);
      } catch (fallbackErr: any) {
        console.warn("[Geolocation] Fallback position failed:", fallbackErr?.message);
        return {
          latitude: null,
          longitude: null,
          accuracy: null,
          isMockLocation: Boolean(tamperReason),
          mockReason: tamperReason,
          geoError: formatGeoError(fallbackErr),
          geoErrorCode: fallbackErr?.code ?? null,
        };
      }
    }

    console.warn("[Geolocation] Could not obtain position:", err?.message);
    return {
      latitude: null,
      longitude: null,
      accuracy: null,
      isMockLocation: Boolean(tamperReason),
      mockReason: tamperReason,
      geoError: formatGeoError(err),
      geoErrorCode: err?.code ?? null,
    };
  }
}

/**
 * Generate a standard Google Maps link for the given coordinates.
 */
export function getGoogleMapsUrl(latitude?: number | null, longitude?: number | null): string | null {
  if (latitude == null || longitude == null) return null;
  return `https://www.google.com/maps?q=${latitude},${longitude}`;
}
