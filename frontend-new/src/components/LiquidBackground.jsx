import { useEffect, useRef, useState } from "react";

/**
 * Soft liquid glow for the dark showcase sections: slow domain-warped noise
 * in Yale Blue on near-black, with goldenrod light where the flow folds.
 * A WebGL fragment shader; purely decorative.
 *
 *   animate    flow slowly (the landing hero); false renders one still frame
 *   intensity  overall brightness, 0..1
 *
 * Cheap and calm by design: drawn at a fraction of the display resolution
 * (the image is soft anyway), capped near 30fps, paused off-screen or in a
 * hidden tab, and still for people who ask for reduced motion. A still one
 * is drawn once and kept as a plain image, so no live GPU layer sits under
 * the page. Without WebGL it falls back to a CSS gradient of the same colours.
 */

const VERT = `attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }`;

const FRAG = `
precision mediump float;
uniform vec2 u_res;
uniform float u_time;
uniform float u_intensity;

float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), u.x),
             mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float fbm(vec2 p) {
  float v = 0.0, a = 0.55;
  mat2 m = mat2(1.6, 1.2, -1.2, 1.6);
  for (int i = 0; i < 3; i++) { v += a * noise(p); p = m * p; a *= 0.45; }
  return v;
}

void main() {
  vec2 uv = gl_FragCoord.xy / u_res.y * 0.85;
  float t = u_time * 0.022;                       // slow: a drift, not a show
  vec2 q = vec2(fbm(uv + vec2(0.0, t)), fbm(uv + vec2(5.2, 1.3) - t));
  vec2 r = vec2(fbm(uv + 2.2 * q + vec2(1.7, 9.2) + t * 1.2),
                fbm(uv + 2.2 * q + vec2(8.3, 2.8) - t * 0.8));
  float f = fbm(uv + 2.4 * r);

  vec3 ink   = vec3(0.043, 0.035, 0.031);          // #0B0908
  vec3 deep  = vec3(0.035, 0.125, 0.200);          // deep yale
  vec3 yale  = vec3(0.090, 0.300, 0.450);          // #0F3B59, lifted
  vec3 mist  = vec3(0.420, 0.560, 0.660);          // cool steel light
  vec3 gold  = vec3(0.859, 0.631, 0.173);          // #DBA12C

  vec3 col = mix(ink, deep, smoothstep(0.30, 0.55, f));
  col = mix(col, yale, smoothstep(0.50, 0.74, f) * 0.85);
  col = mix(col, mist, smoothstep(0.72, 0.92, f) * 0.25);
  float rim = smoothstep(0.56, 0.72, r.x) * smoothstep(0.48, 0.60, f) * (1.0 - smoothstep(0.62, 0.74, f));
  col = mix(col, gold, clamp(rim * 0.85, 0.0, 0.6));

  vec2 c = gl_FragCoord.xy / u_res - 0.5;
  col *= 1.0 - dot(c, c) * 1.3;
  col += (hash(gl_FragCoord.xy + fract(u_time * 7.0)) - 0.5) * 0.02;
  gl_FragColor = vec4(col * u_intensity, 1.0);
}`;

const SCALE = 0.4;         // render resolution vs CSS pixels
const FRAME_MS = 33;       // ~30fps

function fallbackStyle(intensity) {
  return {
    background:
      `radial-gradient(55% 50% at 30% 35%, rgba(15,59,89,${0.8 * intensity}), transparent 70%),` +
      `radial-gradient(35% 30% at 72% 70%, rgba(219,161,44,${0.14 * intensity}), transparent 70%), #0B0908`,
  };
}

export default function LiquidBackground({ animate = true, intensity = 1, className = "", seed = 11 }) {
  const canvasRef = useRef(null);
  const [failed, setFailed] = useState(false);
  const [still, setStill] = useState(null);     // data: URL of the one frame, when not animating

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const moving = animate && !reduced;
    // getContext returns the canvas's existing context on a second run (React
    // runs effects twice in development), so the context is never destroyed in
    // cleanup -- a lost one would make that second run fail. The browser frees
    // it when the canvas leaves the page.
    const gl = canvas.getContext("webgl", { antialias: false, premultipliedAlpha: false,
                                             powerPreference: "low-power", preserveDrawingBuffer: !moving });
    if (!gl || gl.isContextLost()) {
      setFailed(true);
      return undefined;
    }

    const compile = (type, src) => {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      return gl.getShaderParameter(sh, gl.COMPILE_STATUS) ? sh : null;
    };
    const vs = compile(gl.VERTEX_SHADER, VERT);
    const fs = compile(gl.FRAGMENT_SHADER, FRAG);
    if (!vs || !fs) { setFailed(true); return undefined; }
    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { setFailed(true); return undefined; }
    gl.useProgram(prog);

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, "p");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const uRes = gl.getUniformLocation(prog, "u_res");
    const uTime = gl.getUniformLocation(prog, "u_time");
    const uInt = gl.getUniformLocation(prog, "u_intensity");

    let raf = 0, last = 0, visible = true, alive = true;
    const t0 = performance.now() - seed * 1000;

    const resize = () => {
      const r = canvas.getBoundingClientRect();
      const w = Math.max(1, Math.round(r.width * SCALE));
      const h = Math.max(1, Math.round(r.height * SCALE));
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
        gl.viewport(0, 0, w, h);
      }
    };
    const draw = (now) => {
      resize();
      gl.uniform2f(uRes, canvas.width, canvas.height);
      gl.uniform1f(uTime, (now - t0) / 1000);
      gl.uniform1f(uInt, intensity);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };

    if (!moving) {
      draw(performance.now());
      try {
        setStill(canvas.toDataURL("image/png"));   // the canvas then unmounts
      } catch {
        setFailed(true);
      }
      return undefined;
    }

    const loop = (now) => {
      if (!alive) return;
      if (visible && !document.hidden && now - last >= FRAME_MS) {
        draw(now);
        last = now;
      }
      raf = requestAnimationFrame(loop);
    };
    const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; });
    io.observe(canvas);
    raf = requestAnimationFrame(loop);

    return () => {
      alive = false;
      cancelAnimationFrame(raf);
      io.disconnect();
    };
  }, [animate, intensity, seed]);

  return (
    <div aria-hidden="true" className={`pointer-events-none overflow-hidden ${className}`}>
      {failed ? (
        <div className="h-full w-full" style={fallbackStyle(intensity)} />
      ) : still ? (
        <img src={still} alt="" className="block h-full w-full object-cover" draggable={false} />
      ) : (
        <canvas ref={canvasRef} className="block h-full w-full" />
      )}
    </div>
  );
}
