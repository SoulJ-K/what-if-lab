// ============================================================================
// Canvas Sprite Loader & v0.3 Jar Renderer (Retina DPR)
// ============================================================================
import { SKIN, clamp, easeInOut, easeOut } from "./state.js";

const SPRITE_FILES = {
  jarFront: "./assets/jar_front.png",
  cork: "./assets/cork.png",
  moss: "./assets/moss.png",
  fireflyCore: "./assets/firefly_core.png",
  fireflyHalo: "./assets/firefly_halo.png",
};

export function loadSprites() {
  const sprites = {};
  for (const [k, src] of Object.entries(SPRITE_FILES)) {
    const img = new Image();
    img.src = src;
    sprites[k] = img;
  }
  return sprites;
}

export function resizeCanvasAndRect(canvas, ctx) {
  const dpr = Math.min(window.devicePixelRatio || 1, 3);
  const rect = canvas.getBoundingClientRect();
  canvas.width = Math.max(1, Math.round(rect.width * dpr));
  canvas.height = Math.max(1, Math.round(rect.height * dpr));
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const maxJarH = Math.min(rect.height * 0.66, 460);
  const maxJarW = Math.min(rect.width * 0.68, 280);
  const aspect = SKIN.canvasH / SKIN.canvasW;
  let jw = maxJarW;
  let jh = jw * aspect;
  if (jh > maxJarH) {
    jh = maxJarH;
    jw = jh / aspect;
  }
  return {
    x: (rect.width - jw) * 0.5,
    y: (rect.height - jh) * 0.5 + 10,
    w: jw,
    h: jh,
  };
}

function drawFireflies(ctx, sprites, jarRectPx, samples) {
  const { x, y, w, h } = jarRectPx;
  const haloImg = sprites.fireflyHalo;
  const coreImg = sprites.fireflyCore;
  const hasSprites =
    haloImg && haloImg.complete && haloImg.naturalWidth > 0 &&
    coreImg && coreImg.complete && coreImg.naturalWidth > 0;

  for (const s of samples) {
    const cx = x + s.u * w;
    const cy = y + s.v * h;
    const radiusFactor = clamp(s.glowRadiusPt / 14.0, 0.5, 2.2);
    const haloSize = Math.max(16, (76 / 600) * w * s.sizeScale * radiusFactor);
    const coreSize = Math.max(6, (22 / 600) * w * s.sizeScale);

    ctx.save();
    if (hasSprites) {
      ctx.globalCompositeOperation = "screen";
      ctx.globalAlpha = clamp(s.brightness * s.glowIntensity * 0.92, 0.08, 1.0);
      ctx.drawImage(haloImg, cx - haloSize * 0.5, cy - haloSize * 0.5, haloSize, haloSize);

      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = clamp(s.brightness * 0.98, 0.25, 1.0);
      ctx.drawImage(coreImg, cx - coreSize * 0.5, cy - coreSize * 0.5, coreSize, coreSize);
    }

    const pinR = Math.max(1.5, coreSize * 0.24);
    const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, pinR * 1.9);
    grad.addColorStop(0, `rgba(255, 254, 240, ${clamp(s.brightness * 0.92, 0.2, 0.96)})`);
    grad.addColorStop(0.55, `rgba(255, 245, 175, ${clamp(s.brightness * 0.45, 0.08, 0.55)})`);
    grad.addColorStop(1, "rgba(255, 240, 140, 0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(cx, cy, pinR * 1.9, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }
}

function drawCondensationOrb(ctx, jarRectPx, condenseAnim) {
  if (!condenseAnim) return;
  const { x, y, w, h } = jarRectPx;
  const t = clamp(condenseAnim.elapsed / condenseAnim.duration, 0, 1);
  const eased = easeInOut(t);
  const cx = x + SKIN.mouthEntry.x * w;
  const cy = y + (SKIN.mouthEntry.y - 0.14 * (1 - eased)) * h;
  const r = 26 * (1 - eased) + 8;

  ctx.save();
  const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
  g.addColorStop(0, "rgba(255, 250, 210, 0.95)");
  g.addColorStop(0.45, `rgba(255, 224, 118, ${0.65 * (0.5 + 0.5 * eased)})`);
  g.addColorStop(1, "rgba(255, 210, 90, 0)");
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
}

export function renderJarFrame(ctx, sprites, jarRectPx, jar, liveSamples, sim) {
  const inside = liveSamples.filter((s) => !s.isOutside);
  const outside = liveSamples.filter((s) => s.isOutside);
  const { x, y, w, h } = jarRectPx;

  // 1. Contact shadow
  ctx.save();
  const shGrad = ctx.createRadialGradient(x + w * 0.5, y + h * 0.945, 2, x + w * 0.5, y + h * 0.945, w * 0.36);
  shGrad.addColorStop(0, "rgba(0, 0, 0, 0.30)");
  shGrad.addColorStop(1, "rgba(0, 0, 0, 0)");
  ctx.fillStyle = shGrad;
  ctx.beginPath();
  ctx.ellipse(x + w * 0.5, y + h * 0.945, w * 0.36, h * 0.025, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // 2. Optional smoked glass tint
  if (jar.glassTone === "smoked") {
    ctx.save();
    ctx.beginPath();
    SKIN.jarBodyPoly.forEach(([px, py], i) => {
      if (i === 0) ctx.moveTo(x + px * w, y + py * h);
      else ctx.lineTo(x + px * w, y + py * h);
    });
    ctx.closePath();
    ctx.fillStyle = "rgba(18, 22, 30, 0.24)";
    ctx.fill();
    ctx.restore();
  }

  // 3. Moss
  if (sprites.moss.complete && sprites.moss.naturalWidth > 0) {
    ctx.drawImage(sprites.moss, x, y, w, h);
  }

  // 4. Inside fireflies
  drawFireflies(ctx, sprites, jarRectPx, inside);

  // 5. Cork (drawn behind jar_front lip per v0.3 drawOrder)
  if (sprites.cork.complete && sprites.cork.naturalWidth > 0) {
    const lift =
      sim.releaseSession && sim.releaseSession.jarId === jar.id
        ? sim.releaseSession.corkLift
        : easeOut(sim.memoCorkLift);
    ctx.save();
    const pivotX = x + w * 0.5;
    const pivotY = y + h * 0.18;
    ctx.translate(
      pivotX + SKIN.corkLiftOffset.dx * w * lift,
      pivotY + SKIN.corkLiftOffset.dy * h * lift
    );
    ctx.rotate((SKIN.corkLiftOffset.rotateDeg * lift * Math.PI) / 180);
    ctx.drawImage(sprites.cork, -w * 0.5, -h * 0.18, w, h);
    ctx.restore();
  }

  // 6. Jar Front Glass + Twine
  if (sprites.jarFront.complete && sprites.jarFront.naturalWidth > 0) {
    ctx.drawImage(sprites.jarFront, x, y, w, h);
  }

  // 7. Condensation orb
  drawCondensationOrb(ctx, jarRectPx, sim.condenseAnim);

  // 8. Outside released fireflies (in front of glass)
  drawFireflies(ctx, sprites, jarRectPx, outside);
}
