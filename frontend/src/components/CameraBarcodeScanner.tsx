"use client";

import React, { useEffect, useRef, useState, useCallback } from "react";
import {
  Camera,
  CameraOff,
  X,
  RefreshCw,
  Zap,
  ZapOff,
  AlertCircle,
  Lock,
  ArrowRight,
  Loader2,
  SwitchCamera,
  ImagePlus,
  Focus,
} from "lucide-react";
import { decodeCanvasFrame, decodeQrFromImageFile } from "@/lib/qrImageDecoder";

interface CameraBarcodeScannerProps {
  isOpen: boolean;
  onScan: (code: string) => void;
  onClose: () => void;
  qrOnly?: boolean;
  title?: string;
  subtitle?: string;
}

interface CameraDeviceOption {
  id: string;
  label: string;
  isBack: boolean;
  isFront: boolean;
}

export const CameraBarcodeScanner: React.FC<CameraBarcodeScannerProps> = ({
  isOpen,
  onScan,
  onClose,
  qrOnly = false,
  title,
  subtitle,
}) => {
  const [cameras, setCameras] = useState<CameraDeviceOption[]>([]);
  const [selectedCameraId, setSelectedCameraId] = useState<string>("");
  const [activeFacingMode, setActiveFacingMode] = useState<"environment" | "user">("environment");
  const [isScanning, setIsScanning] = useState<boolean>(false);
  const [isStarting, setIsStarting] = useState<boolean>(false);
  const [error, setError] = useState<{
    type: "permission" | "busy" | "insecure" | "notfound" | "generic";
    message: string;
  } | null>(null);
  const [torchOn, setTorchOn] = useState<boolean>(false);
  const [hasTorch, setHasTorch] = useState<boolean>(false);
  const [manualCode, setManualCode] = useState<string>("");

  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const scanTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const isStartingRef = useRef<boolean>(false);
  const scanHandledRef = useRef<boolean>(false);
  const onScanRef = useRef(onScan);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onScanRef.current = onScan;
  }, [onScan]);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  const playScanChime = () => {
    try {
      const AudioContextClass =
        window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      if (!AudioContextClass) return;
      const audioCtx = new AudioContextClass();
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(880, audioCtx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(1320, audioCtx.currentTime + 0.12);
      gain.gain.setValueAtTime(0.2, audioCtx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.01, audioCtx.currentTime + 0.15);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start();
      osc.stop(audioCtx.currentTime + 0.15);
    } catch {
      // Ignore audio autoplay restrictions
    }
  };

  const stopCamera = useCallback(async () => {
    if (scanTimerRef.current) {
      clearInterval(scanTimerRef.current);
      scanTimerRef.current = null;
    }

    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => {
        try {
          track.enabled = false;
          track.stop();
        } catch {}
      });
      streamRef.current = null;
    }

    if (videoRef.current) {
      try {
        videoRef.current.pause();
        videoRef.current.srcObject = null;
      } catch {}
    }

    setIsScanning(false);
    setTorchOn(false);
    setHasTorch(false);
  }, []);

  const handleDecoded = useCallback(
    (decodedText: string) => {
      if (scanHandledRef.current) return;
      scanHandledRef.current = true;
      playScanChime();
      if (typeof navigator !== "undefined" && navigator.vibrate) {
        navigator.vibrate(100);
      }
      stopCamera().finally(() => {
        onScanRef.current(decodedText);
        onCloseRef.current();
      });
    },
    [stopCamera]
  );

  const startScanner = useCallback(
    async (
      targetFacing: "environment" | "user" = "environment",
      preferredCamId?: string
    ) => {
      if (isStartingRef.current) return;
      isStartingRef.current = true;
      setIsStarting(true);
      setError(null);
      scanHandledRef.current = false;

      try {
        // 1. Insecure Context Check
        if (
          typeof window !== "undefined" &&
          !window.isSecureContext &&
          window.location.hostname !== "localhost" &&
          window.location.hostname !== "127.0.0.1"
        ) {
          setError({
            type: "insecure",
            message:
              "Browsers block camera access over plain HTTP connections on local IP. Access using HTTPS or localhost.",
          });
          return;
        }

        // 2. MediaDevices API Check
        if (
          typeof navigator === "undefined" ||
          !navigator.mediaDevices ||
          !navigator.mediaDevices.getUserMedia
        ) {
          setError({
            type: "notfound",
            message:
              "Camera hardware or video streaming API is not available in this browser.",
          });
          return;
        }

        // 3. Stop any existing stream and give iOS WebKit a brief cooldown
        await stopCamera();
        await new Promise((r) => setTimeout(r, 180));

        // 4. Enumerate known cameras if permission already granted
        let availableVideoDevices: MediaDeviceInfo[] = [];
        try {
          const allDevs = await navigator.mediaDevices.enumerateDevices();
          availableVideoDevices = allDevs.filter((d) => d.kind === "videoinput");
        } catch {}

        const backCams = availableVideoDevices.filter((d) => {
          const l = (d.label || "").toLowerCase();
          return l.includes("back") || l.includes("rear") || l.includes("environment");
        });
        const knownBackCam =
          backCams.find((d) => {
            const l = (d.label || "").toLowerCase();
            return (
              !l.includes("ultra") &&
              !l.includes("telephoto") &&
              !l.includes("macro") &&
              !l.includes("depth")
            );
          }) || backCams[0];

        // 5. Build getUserMedia constraint candidates (using ideal constraints for iOS WebKit compatibility)
        type StreamCandidate = {
          constraints: MediaStreamConstraints;
          facing: "environment" | "user";
          desc: string;
        };
        const candidates: StreamCandidate[] = [];

        if (preferredCamId) {
          candidates.push({
            constraints: {
              audio: false,
              video: {
                deviceId: { ideal: preferredCamId },
                width: { ideal: 1280 },
                height: { ideal: 720 },
                frameRate: { ideal: 30 },
              },
            },
            facing: targetFacing,
            desc: "Preferred device HD",
          });
          candidates.push({
            constraints: {
              audio: false,
              video: { deviceId: { ideal: preferredCamId } },
            },
            facing: targetFacing,
            desc: "Preferred device basic",
          });
        } else if (targetFacing === "environment") {
          candidates.push({
            constraints: {
              audio: false,
              video: {
                facingMode: { ideal: "environment" },
                width: { ideal: 1280 },
                height: { ideal: 720 },
                frameRate: { ideal: 30 },
              },
            },
            facing: "environment",
            desc: "Ideal environment HD 30fps",
          });
          candidates.push({
            constraints: {
              audio: false,
              video: { facingMode: { ideal: "environment" } },
            },
            facing: "environment",
            desc: "Ideal environment basic",
          });
          if (knownBackCam?.deviceId) {
            candidates.push({
              constraints: {
                audio: false,
                video: {
                  deviceId: { ideal: knownBackCam.deviceId },
                  width: { ideal: 1280 },
                  height: { ideal: 720 },
                },
              },
              facing: "environment",
              desc: "Explicit main rear camera",
            });
          }
          candidates.push({
            constraints: {
              audio: false,
              video: { facingMode: { ideal: "user" } },
            },
            facing: "user",
            desc: "Fallback front camera",
          });
        } else {
          candidates.push({
            constraints: {
              audio: false,
              video: {
                facingMode: { ideal: "user" },
                width: { ideal: 1280 },
                height: { ideal: 720 },
                frameRate: { ideal: 30 },
              },
            },
            facing: "user",
            desc: "Ideal front HD",
          });
          candidates.push({
            constraints: {
              audio: false,
              video: { facingMode: { ideal: "user" } },
            },
            facing: "user",
            desc: "Ideal front basic",
          });
        }

        let stream: MediaStream | null = null;
        let chosenFacing: "environment" | "user" = targetFacing;
        let lastErr: unknown = null;

        for (const cand of candidates) {
          try {
            stream = await navigator.mediaDevices.getUserMedia(cand.constraints);
            chosenFacing = cand.facing;
            break;
          } catch (e) {
            lastErr = e;
          }
        }

        if (!stream) {
          throw lastErr || new Error("Unable to access camera stream.");
        }

        streamRef.current = stream;
        setActiveFacingMode(chosenFacing);

        // 6. Attach stream to <video> and wait for loadedmetadata + play() (required on iOS WebKit)
        const video = videoRef.current;
        if (!video) {
          await stopCamera();
          return;
        }

        video.setAttribute("playsinline", "true");
        video.setAttribute("webkit-playsinline", "true");
        video.playsInline = true;
        video.muted = true;
        video.autoplay = true;
        video.srcObject = stream;

        await new Promise<void>((resolve) => {
          if (video.readyState >= 1) {
            resolve();
            return;
          }
          const onMeta = () => {
            video.removeEventListener("loadedmetadata", onMeta);
            resolve();
          };
          video.addEventListener("loadedmetadata", onMeta);
          setTimeout(resolve, 1500);
        });

        try {
          await video.play();
        } catch {
          // Some browsers resolve play asynchronously
        }

        // 7. Apply continuous autofocus & detect torch capability on the live track
        const videoTrack = stream.getVideoTracks()[0];
        if (videoTrack && typeof videoTrack.getCapabilities === "function") {
          try {
            const caps = videoTrack.getCapabilities() as MediaTrackCapabilities & {
              torch?: boolean;
              focusMode?: string[];
            };
            setHasTorch(Boolean(caps.torch));
            if (Array.isArray(caps.focusMode) && caps.focusMode.includes("continuous")) {
              await videoTrack.applyConstraints({
                advanced: [{ focusMode: "continuous" } as MediaTrackConstraintSet],
              });
            }
          } catch {
            setHasTorch(false);
          }
        }

        // 8. Enumerate camera list for selector dropdown
        try {
          const freshDevs = await navigator.mediaDevices.enumerateDevices();
          const videoDevs: CameraDeviceOption[] = freshDevs
            .filter((d) => d.kind === "videoinput")
            .map((d, idx) => {
              const label = d.label || `Camera ${idx + 1}`;
              const lower = label.toLowerCase();
              const isBack =
                lower.includes("back") ||
                lower.includes("rear") ||
                lower.includes("environment");
              const isFront =
                lower.includes("front") ||
                lower.includes("user") ||
                lower.includes("face");
              return { id: d.deviceId, label, isBack, isFront };
            });

          if (videoDevs.length > 0) {
            setCameras(videoDevs);
            if (!preferredCamId) {
              const activeTrackId = videoTrack?.getSettings?.().deviceId;
              if (activeTrackId && videoDevs.some((d) => d.id === activeTrackId)) {
                setSelectedCameraId(activeTrackId);
              } else {
                const matched = videoDevs.find((d) =>
                  chosenFacing === "environment" ? d.isBack : d.isFront
                );
                setSelectedCameraId(matched ? matched.id : videoDevs[0].id);
              }
            } else {
              setSelectedCameraId(preferredCamId);
            }
          }
        } catch {}

        setIsScanning(true);
        setError(null);

        // 9. Start ~10-11 FPS full-frame JS ZXing decoding loop (avoids html5-qrcode iOS qrbox bugs)
        if (!canvasRef.current) {
          canvasRef.current = document.createElement("canvas");
        }
        const offscreen = canvasRef.current;
        let decodingInFlight = false;

        scanTimerRef.current = setInterval(() => {
          if (scanHandledRef.current || decodingInFlight) return;
          const v = videoRef.current;
          if (!v || v.readyState < 2 || !v.videoWidth || !v.videoHeight) return;

          decodingInFlight = true;
          try {
            const maxDim = 960;
            const scale = Math.min(1, maxDim / Math.max(v.videoWidth, v.videoHeight));
            const w = Math.max(1, Math.round(v.videoWidth * scale));
            const h = Math.max(1, Math.round(v.videoHeight * scale));
            if (offscreen.width !== w || offscreen.height !== h) {
              offscreen.width = w;
              offscreen.height = h;
            }
            const ctx = offscreen.getContext("2d", { willReadFrequently: true });
            if (ctx) {
              ctx.drawImage(v, 0, 0, w, h);
              const decoded = decodeCanvasFrame(offscreen, qrOnly);
              if (decoded) {
                handleDecoded(decoded);
              }
            }
          } finally {
            decodingInFlight = false;
          }
        }, 95);
      } catch (err: unknown) {
        const e = err as { message?: string; name?: string };
        const errMsg = String(e?.message || err || "").toLowerCase();
        const errName = String(e?.name || "");

        if (
          errName === "NotAllowedError" ||
          errMsg.includes("permission denied") ||
          errMsg.includes("not allowed") ||
          errMsg.includes("permission")
        ) {
          setError({
            type: "permission",
            message: "Camera permission is currently blocked by your browser settings.",
          });
        } else if (
          errName === "NotReadableError" ||
          errName === "TrackStartError" ||
          errMsg.includes("could not start video source") ||
          errMsg.includes("in use") ||
          errMsg.includes("busy")
        ) {
          setError({
            type: "busy",
            message:
              "Your camera is currently in use or busy in another tab/app.",
          });
        } else if (
          errName === "OverconstrainedError" ||
          errName === "NotFoundError" ||
          errMsg.includes("not found") ||
          errMsg.includes("overconstrained")
        ) {
          setError({
            type: "notfound",
            message: "Requested camera hardware is not available on this device.",
          });
        } else {
          setError({
            type: "generic",
            message:
              e?.message || "Could not establish video connection with the camera hardware.",
          });
        }
        setIsScanning(false);
      } finally {
        setIsStarting(false);
        isStartingRef.current = false;
      }
    },
    [stopCamera, handleDecoded, qrOnly]
  );

  // Start/stop camera strictly when isOpen changes
  useEffect(() => {
    if (!isOpen) {
      stopCamera();
      return;
    }
    const timer = setTimeout(() => {
      startScanner("environment");
    }, 150);

    return () => {
      clearTimeout(timer);
      stopCamera();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen]);

  const toggleTorch = async () => {
    const track = streamRef.current?.getVideoTracks()[0];
    if (!track || !hasTorch) return;
    try {
      await track.applyConstraints({
        advanced: [{ torch: !torchOn } as MediaTrackConstraintSet],
      });
      setTorchOn(!torchOn);
    } catch {}
  };

  const toggleFlipCamera = async () => {
    const nextFacing = activeFacingMode === "environment" ? "user" : "environment";
    setActiveFacingMode(nextFacing);
    await startScanner(nextFacing);
  };

  const handleCameraChange = async (newCameraId: string) => {
    setSelectedCameraId(newCameraId);
    const chosen = cameras.find((c) => c.id === newCameraId);
    const facing = chosen?.isBack
      ? "environment"
      : chosen?.isFront
      ? "user"
      : activeFacingMode;
    setActiveFacingMode(facing);
    await startScanner(facing, newCameraId);
  };

  const handleRefocus = async () => {
    const track = streamRef.current?.getVideoTracks()[0];
    if (track && typeof track.getCapabilities === "function") {
      try {
        const caps = track.getCapabilities() as MediaTrackCapabilities & {
          focusMode?: string[];
        };
        if (Array.isArray(caps.focusMode) && caps.focusMode.includes("continuous")) {
          await track.applyConstraints({
            advanced: [{ focusMode: "continuous" } as MediaTrackConstraintSet],
          });
          return;
        }
      } catch {}
    }
    await startScanner(activeFacingMode, selectedCameraId || undefined);
  };

  const handleManualSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!manualCode.trim()) return;
    stopCamera().finally(() => {
      onScanRef.current(manualCode.trim());
      onCloseRef.current();
    });
  };

  const handlePhotoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      setError(null);
      await stopCamera();
      const decoded = await decodeQrFromImageFile(file, qrOnly);
      playScanChime();
      onScanRef.current(decoded);
      onCloseRef.current();
    } catch {
      setError({
        type: "generic",
        message:
          "Could not detect a QR code in that photo. Try holding the camera steady and retaking, or use the live scanner.",
      });
    }
  };

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-60 bg-slate-950/85 backdrop-blur-md flex items-center justify-center p-3 sm:p-4 overflow-y-auto">
      <div className="bg-white dark:bg-slate-900 rounded-3xl max-w-lg w-full border border-slate-200 dark:border-slate-800 shadow-2xl overflow-hidden my-auto max-h-[92vh] flex flex-col">
        {/* Header */}
        <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center justify-between bg-slate-50 dark:bg-slate-800/50 shrink-0">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-purple-600 text-white flex items-center justify-center shadow-md shadow-purple-600/30">
              <Camera className="w-4 h-4" />
            </div>
            <div>
              <h3 className="font-bold text-slate-900 dark:text-white text-sm">
                {title || (qrOnly ? "QR Code Check-In Scanner" : "Barcode Camera Scanner")}
              </h3>
              <p className="text-[11px] text-slate-500">
                {subtitle ||
                  (qrOnly
                    ? "Point your camera at the check-in QR code (move closer/farther to focus)"
                    : "Point your camera directly at the product barcode")}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              stopCamera();
              onClose();
            }}
            className="p-1.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 rounded-full hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Viewport */}
        <div className="p-4 sm:p-5 flex flex-col items-center overflow-y-auto space-y-3.5">
          <div className="relative w-full aspect-4/3 max-w-sm rounded-2xl overflow-hidden bg-slate-950 border-2 border-indigo-500/50 shadow-inner flex items-center justify-center">
            <video
              ref={videoRef}
              autoPlay
              muted
              playsInline
              className="w-full h-full object-cover"
            />

            {isScanning && !error && (
              <>
                <div className="absolute top-2.5 right-2.5 z-10">
                  <div className="px-2.5 py-1 rounded-full bg-slate-900/85 backdrop-blur-xs text-[10px] font-semibold text-white/90 flex items-center gap-1.5 shadow-sm border border-white/10">
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                    <span>
                      {activeFacingMode === "environment" ? "Rear Camera" : "Front Camera"}
                    </span>
                  </div>
                </div>

                <div className="absolute inset-0 pointer-events-none flex flex-col items-center justify-center p-6">
                  <div className="w-full max-w-[230px] aspect-square border-2 border-indigo-400/80 rounded-2xl relative shadow-[0_0_0_9999px_rgba(0,0,0,0.28)]">
                    <div className="absolute -top-0.5 -left-0.5 w-6 h-6 border-t-4 border-l-4 border-indigo-400 rounded-tl-xl" />
                    <div className="absolute -top-0.5 -right-0.5 w-6 h-6 border-t-4 border-r-4 border-indigo-400 rounded-tr-xl" />
                    <div className="absolute -bottom-0.5 -left-0.5 w-6 h-6 border-b-4 border-l-4 border-indigo-400 rounded-bl-xl" />
                    <div className="absolute -bottom-0.5 -right-0.5 w-6 h-6 border-b-4 border-r-4 border-indigo-400 rounded-br-xl" />
                    <div className="absolute top-1/2 left-3 right-3 h-0.5 bg-indigo-400/80 shadow-[0_0_8px_#818cf8] animate-pulse" />
                  </div>
                </div>
              </>
            )}

            {isStarting && !error && (
              <div className="absolute inset-0 bg-slate-950/90 flex flex-col items-center justify-center gap-3 text-white z-20">
                <Loader2 className="w-8 h-8 animate-spin text-indigo-400" />
                <span className="text-xs font-semibold">Connecting to camera stream...</span>
              </div>
            )}

            {error && (
              <div className="absolute inset-0 bg-slate-900/95 backdrop-blur-xs flex flex-col items-center justify-center p-5 text-center text-white space-y-3 z-10">
                <div className="w-12 h-12 rounded-2xl bg-rose-500/20 text-rose-400 border border-rose-500/30 flex items-center justify-center">
                  {error.type === "permission" ? (
                    <Lock className="w-6 h-6" />
                  ) : error.type === "busy" ? (
                    <CameraOff className="w-6 h-6" />
                  ) : (
                    <AlertCircle className="w-6 h-6" />
                  )}
                </div>
                <div className="space-y-1 max-w-xs">
                  <h4 className="text-sm font-bold text-white">
                    {error.type === "permission"
                      ? "Camera Permission Denied"
                      : error.type === "busy"
                      ? "Camera Busy / In Use"
                      : error.type === "insecure"
                      ? "Connection Not Secure"
                      : "Camera Stream Unavailable"}
                  </h4>
                  <p className="text-[11px] text-slate-300 leading-relaxed">{error.message}</p>
                </div>
                <div className="flex items-center gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() =>
                      startScanner(activeFacingMode, selectedCameraId || undefined)
                    }
                    disabled={isStarting}
                    className="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-xs shadow-md shadow-indigo-600/30 flex items-center gap-1.5 transition-colors cursor-pointer"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${isStarting ? "animate-spin" : ""}`} />
                    <span>Try Again</span>
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Controls Bar */}
          <div className="w-full flex items-center justify-between gap-2 flex-wrap">
            <button
              type="button"
              onClick={toggleFlipCamera}
              disabled={isStarting}
              className="px-3.5 py-1.5 rounded-xl text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer bg-slate-100 hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-800 dark:text-slate-200 disabled:opacity-50"
            >
              <SwitchCamera className={`w-3.5 h-3.5 ${isStarting ? "animate-spin" : ""}`} />
              <span>{activeFacingMode === "environment" ? "Flip to Front" : "Flip to Rear"}</span>
            </button>

            {cameras.length > 1 && (
              <div className="flex items-center gap-1.5 flex-1 min-w-[160px]">
                <Camera className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                <select
                  value={selectedCameraId}
                  onChange={(e) => handleCameraChange(e.target.value)}
                  disabled={isStarting}
                  className="w-full px-2.5 py-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-xs font-semibold text-slate-700 dark:text-slate-200 outline-hidden focus:ring-2 focus:ring-indigo-500 truncate disabled:opacity-50"
                >
                  {cameras.map((cam, idx) => (
                    <option key={cam.id} value={cam.id}>
                      {cam.label || (cam.isBack ? `Rear Camera ${idx + 1}` : `Camera ${idx + 1}`)}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {isScanning && (
              <button
                type="button"
                onClick={handleRefocus}
                disabled={isStarting}
                className="px-3 py-1.5 rounded-xl text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer bg-slate-100 hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 disabled:opacity-50"
                title="Re-trigger camera autofocus"
              >
                <Focus className="w-3.5 h-3.5" />
                <span>Refocus</span>
              </button>
            )}

            <label className="px-3 py-1.5 rounded-xl text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer bg-indigo-50 hover:bg-indigo-100 dark:bg-indigo-950/60 dark:hover:bg-indigo-900/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800">
              <input
                ref={fileInputRef}
                type="file"
                accept="image/*"
                capture="environment"
                onChange={handlePhotoUpload}
                className="sr-only"
              />
              <ImagePlus className="w-3.5 h-3.5" />
              <span>Scan Photo</span>
            </label>

            {hasTorch && (
              <button
                type="button"
                onClick={toggleTorch}
                className={`px-3 py-1.5 rounded-xl text-xs font-semibold flex items-center gap-1.5 transition-colors cursor-pointer ${
                  torchOn
                    ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                    : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                }`}
              >
                {torchOn ? <ZapOff className="w-3.5 h-3.5" /> : <Zap className="w-3.5 h-3.5" />}
                <span>{torchOn ? "Flash Off" : "Flash On"}</span>
              </button>
            )}
          </div>

          {/* Fallback: Manual Input */}
          <div className="w-full pt-2 border-t border-slate-100 dark:border-slate-800/80">
            <span className="text-[11px] font-semibold text-slate-500 block mb-1.5">
              Or enter code directly:
            </span>
            <form onSubmit={handleManualSubmit} className="flex gap-2">
              <input
                type="text"
                value={manualCode}
                onChange={(e) => setManualCode(e.target.value)}
                placeholder="Paste QR token or code..."
                className="flex-1 px-3 py-1.5 text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white outline-hidden focus:ring-2 focus:ring-indigo-500"
              />
              <button
                type="submit"
                disabled={!manualCode.trim()}
                className="px-3.5 py-1.5 rounded-xl bg-slate-900 dark:bg-indigo-600 text-white text-xs font-bold hover:bg-slate-800 dark:hover:bg-indigo-700 transition-colors disabled:opacity-40 flex items-center gap-1 cursor-pointer"
              >
                <span>Submit</span>
                <ArrowRight className="w-3.5 h-3.5" />
              </button>
            </form>
          </div>
        </div>
      </div>
    </div>
  );
};
