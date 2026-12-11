import ZXing from "html5-qrcode/third_party/zxing-js.umd.js";

let qrReaderInstance: InstanceType<typeof ZXing.QRCodeReader> | null = null;
let multiReaderInstance: InstanceType<typeof ZXing.MultiFormatReader> | null = null;

function getZxingReader(qrOnly: boolean) {
  const hints = new Map();
  hints.set(ZXing.DecodeHintType.TRY_HARDER, true);

  if (qrOnly) {
    if (!qrReaderInstance) {
      qrReaderInstance = new ZXing.QRCodeReader();
    }
    return { reader: qrReaderInstance, hints };
  }

  if (!multiReaderInstance) {
    hints.set(ZXing.DecodeHintType.POSSIBLE_FORMATS, [
      ZXing.BarcodeFormat.CODE_128,
      ZXing.BarcodeFormat.CODE_93,
      ZXing.BarcodeFormat.CODE_39,
      ZXing.BarcodeFormat.EAN_13,
      ZXing.BarcodeFormat.EAN_8,
      ZXing.BarcodeFormat.UPC_A,
      ZXing.BarcodeFormat.UPC_E,
      ZXing.BarcodeFormat.ITF,
      ZXing.BarcodeFormat.QR_CODE,
    ]);
    multiReaderInstance = new ZXing.MultiFormatReader();
    multiReaderInstance.setHints(hints);
  }
  return { reader: multiReaderInstance, hints };
}

/**
 * Fast, cross-browser (iOS WebKit + Android Chrome) canvas frame decoder using ZXing JS.
 * Converts RGBA ImageData to 1-byte grayscale luminance so RGBLuminanceSource decodes cleanly.
 */
export function decodeCanvasFrame(canvas: HTMLCanvasElement, qrOnly = true): string | null {
  const w = canvas.width;
  const h = canvas.height;
  if (!w || !h) return null;

  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;

  const rgba = ctx.getImageData(0, 0, w, h).data;
  const totalPixels = w * h;
  const luminances = new Uint8ClampedArray(totalPixels);
  for (let i = 0, p = 0; i < totalPixels; i++, p += 4) {
    luminances[i] = (rgba[p] * 77 + rgba[p + 1] * 150 + rgba[p + 2] * 29) >> 8;
  }

  try {
    const source = new ZXing.RGBLuminanceSource(luminances, w, h);
    const bitmap = new ZXing.BinaryBitmap(new ZXing.HybridBinarizer(source));
    const { reader, hints } = getZxingReader(qrOnly);
    const res = qrOnly ? reader.decode(bitmap, hints) : reader.decodeWithState(bitmap);
    const text = res?.getText?.();
    return text ? String(text).trim() : null;
  } catch {
    return null;
  }
}

function loadImageFromFile(
  file: File
): Promise<{
  width: number;
  height: number;
  draw: (
    ctx: CanvasRenderingContext2D,
    sx: number,
    sy: number,
    sw: number,
    sh: number,
    dx: number,
    dy: number,
    dw: number,
    dh: number
  ) => void;
  cleanup: () => void;
}> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      resolve({
        width: img.naturalWidth || img.width,
        height: img.naturalHeight || img.height,
        draw: (ctx, sx, sy, sw, sh, dx, dy, dw, dh) => {
          ctx.drawImage(img, sx, sy, sw, sh, dx, dy, dw, dh);
        },
        cleanup: () => URL.revokeObjectURL(url),
      });
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("Could not load image file."));
    };
    img.src = url;
  });
}

async function tryDecodeCanvas(canvas: HTMLCanvasElement, qrOnly: boolean): Promise<string | null> {
  // 1. Fast pure-JS ZXing decode (consistent across iOS WebKit & Android)
  const zxingRes = decodeCanvasFrame(canvas, qrOnly);
  if (zxingRes) return zxingRes;

  // 2. Fallback to native BarcodeDetector if present
  try {
    const BD = (
      window as unknown as {
        BarcodeDetector?: new (opts?: { formats?: string[] }) => {
          detect: (src: HTMLCanvasElement) => Promise<Array<{ rawValue?: string }>>;
        };
      }
    ).BarcodeDetector;
    if (BD) {
      const detector = new BD(qrOnly ? { formats: ["qr_code"] } : undefined);
      const results = await detector.detect(canvas);
      const hit = results.find((r) => r.rawValue && r.rawValue.trim());
      if (hit?.rawValue) return hit.rawValue.trim();
    }
  } catch {
    // Ignore unsupported BarcodeDetector
  }

  return null;
}

/**
 * Decode a QR code (or barcode) from a mobile camera photo.
 * Downscales high-megapixel iPhone photos cleanly and retries with a center crop + high-contrast pass.
 */
export async function decodeQrFromImageFile(file: File, qrOnly = true): Promise<string> {
  const loaded = await loadImageFromFile(file);
  try {
    const { width, height } = loaded;
    const maxDim = 1280;
    const scale = Math.min(1, maxDim / Math.max(width, height));
    const targetW = Math.max(1, Math.round(width * scale));
    const targetH = Math.max(1, Math.round(height * scale));

    // Pass 1: Full image scaled to <= 1280px
    const canvas1 = document.createElement("canvas");
    canvas1.width = targetW;
    canvas1.height = targetH;
    const ctx1 = canvas1.getContext("2d", { willReadFrequently: true });
    if (ctx1) {
      ctx1.fillStyle = "#ffffff";
      ctx1.fillRect(0, 0, targetW, targetH);
      loaded.draw(ctx1, 0, 0, width, height, 0, 0, targetW, targetH);
      const res1 = await tryDecodeCanvas(canvas1, qrOnly);
      if (res1) return res1;
    }

    // Pass 2: Center 65% crop
    const cropSize = Math.round(Math.min(width, height) * 0.65);
    const sx = Math.max(0, Math.round((width - cropSize) / 2));
    const sy = Math.max(0, Math.round((height - cropSize) / 2));
    const cropOut = Math.min(1000, Math.max(500, cropSize));
    const canvas2 = document.createElement("canvas");
    canvas2.width = cropOut;
    canvas2.height = cropOut;
    const ctx2 = canvas2.getContext("2d", { willReadFrequently: true });
    if (ctx2) {
      ctx2.fillStyle = "#ffffff";
      ctx2.fillRect(0, 0, cropOut, cropOut);
      loaded.draw(ctx2, sx, sy, cropSize, cropSize, 0, 0, cropOut, cropOut);
      const res2 = await tryDecodeCanvas(canvas2, qrOnly);
      if (res2) return res2;

      // Pass 3: High-contrast threshold for screen glare
      const imgData = ctx2.getImageData(0, 0, cropOut, cropOut);
      const data = imgData.data;
      let sum = 0;
      for (let i = 0; i < data.length; i += 4) {
        sum += 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
      }
      const avg = sum / (data.length / 4);
      for (let i = 0; i < data.length; i += 4) {
        const lum = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
        const v = lum > avg * 0.92 ? 255 : 0;
        data[i] = v;
        data[i + 1] = v;
        data[i + 2] = v;
      }
      ctx2.putImageData(imgData, 0, 0);
      const res3 = await tryDecodeCanvas(canvas2, qrOnly);
      if (res3) return res3;
    }

    throw new Error("Could not detect a QR code in the captured photo.");
  } finally {
    loaded.cleanup();
  }
}
