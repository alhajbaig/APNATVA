/**
 * APNATVA SignalOrb — Vanilla WebGL2 port of React Bits <SignalOrb />
 * Pure #version 300 es volumetric cloud shader with zero external dependencies.
 * Adds smooth per-frame RGB tint/highlight interpolation for fluid state changes.
 */
(function (window) {
  "use strict";

  const RATES = { idle: 0.065, listening: 0.44, thinking: 0.82, speaking: 0.94 };

  const FRAGMENT = `#version 300 es
precision highp float;
uniform float time;
uniform vec2 resolution;
uniform vec3 tint;
uniform vec3 light;
uniform vec2 cursor;
uniform vec4 motion;
uniform float intensity;
out vec4 color;

float grain(vec2 p) {
  vec3 q = fract(p.xyx * vec3(0.1031, 0.103, 0.0973));
  q += dot(q, q.yzx + 33.33);
  return fract((q.x + q.y) * q.z);
}

float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(grain(i), grain(i + vec2(1, 0)), f.x),
             mix(grain(i + vec2(0, 1)), grain(i + 1.0), f.x), f.y) - 0.5;
}

float haze(vec2 p) {
  mat2 m = mat2(1.69, 1.27, -1.27, 1.69);
  return noise(p) + 0.48 * noise(m*p) + 0.24 * noise(m*m*p) + 0.12 * noise(m*m*m*p);
}

float speechRipple(float a, float t, float energy) {
  float roll = sin(2.0*a + t*3.1 + 0.6*sin(2.4*t));
  float swell = sin(3.0*a - t*3.9 + 1.2*sin(1.9*t));
  float ripple = sin(5.0*a + t*5.8 + roll) + 0.5*sin(7.0*a - t*4.4 + swell);
  return (0.51 + 0.49*energy) * (0.038*roll + 0.045*swell + 0.019*ripple);
}

void main() {
  vec2 uv = gl_FragCoord.xy / resolution.x * 2.0 - 1.0;
  float t = time;
  float energy = motion.x, listen = motion.y, wave = motion.z, speak = motion.w;
  float small = 1.0 - smoothstep(36.0, 124.0, resolution.y);
  float radius = 0.84 + 0.024*listen + 0.006*sin(t*2.0) + energy*0.076 - 0.018*speak;
  float ripple = speechRipple(atan(uv.y, uv.x + 0.00001), t, energy);
  ripple *= speak * smoothstep(0.0, 0.68, length(uv));
  float peak = max(0.0, radius + ripple - 0.92);
  radius += ripple - peak * peak / (peak + 0.07);

  vec2 p = uv / radius;
  float phase = (5.1 - small*0.4)*p.x - 3.2*t + 0.34*sin(p.x*2.4 + t*1.6) - cursor.x*0.7;
  float crest = sin(phase);
  float swell = 0.5 + 0.5*sin(2.2*t);
  p /= vec2(1.0 + wave*0.032, 1.0 - wave*0.059);
  p.y -= wave * (0.03 + 0.019*swell) * crest;
  float d = length(p) - 1.0;
  float aa = max(1.0/resolution.x, 0.5*fwidth(d));
  float coverage = 1.0 - smoothstep(-aa, aa, d);
  if (coverage <= 0.0) { color = vec4(0.0); return; }

  vec3 mist = mix(light, vec3(1.0), 0.65);
  vec3 deep = tint * vec3(0.17, 0.14, 0.28);
  float z = sqrt(max(0.0, 1.0 - dot(p, p)));
  float arc = 1.0 - z;
  vec2 q = p - cursor * vec2(0.12, 0.16) * z;
  q *= 1.0 + 0.80*arc;
  float angle = (0.18 + 0.24*sin(0.82*t) + (0.56 + speak*0.32)*z) * (1.0 - 0.63*wave);
  q = mat2(cos(angle), sin(angle), -sin(angle), cos(angle)) * q;
  float band = (0.23 + 0.094*swell) * sin(phase + 2.1*arc);
  q.y -= 0.54*arc;
  q.y += mix(0.24*sin(q.x*3.6 - t*1.3), -0.46*band, wave) - energy*0.22 + ripple*0.85;

  vec2 drift = vec2(haze(q*1.45 - vec2(t*0.42, 0.7)), haze(q*1.15 + vec2(2.0, t*0.36)));
  vec2 flow = q + 0.62*drift;
  float vapor = haze(flow*1.7 - vec2(0.31*t, 0.0));
  float wisps = haze(flow*vec2(2.6, 6.4) + vapor*0.78 - t*0.16);
  float h = q.y - 0.54*wave*band + (0.44*drift.y + 0.36*vapor + (1.0-small)*0.092*wisps)*(1.0 - 0.30*wave);

  float shade = 0.26*vapor + 0.35*drift.x - 0.18*drift.y;
  float offset = p.x + 0.27 + shade;
  float beam = exp(-1.85*offset*offset);
  float cloud = h + 0.072*wisps*(1.0-small) + 0.10*drift.y;
  float height = p.y + 0.61*drift.y + 0.15*vapor;
  vec3 air = mix(tint, light, 0.49 + 0.41*beam);
  vec3 sky = mix(air, tint*0.54, smoothstep(0.06, 1.57, height)*(0.77 + 0.23*wave));
  float density = smoothstep(-0.15, 0.28 + 0.06*wave, cloud);
  float scatter = smoothstep(-0.41, 0.16, h)*(1.0 - smoothstep(0.12, 0.68, cloud));
  sky = mix(sky, mist, (0.22 + 0.69*beam - 0.08*wave + 0.09*small)*scatter);

  float wake = p.y + 0.25 - 0.23*sin(phase + 0.84 + 2.3*arc) + 0.26*vapor;
  float fold = mix(h + 0.34 + 0.37*drift.x - 0.14*flow.x, wake, 0.55*wave);
  float front = smoothstep(-0.32, 0.13, fold);
  vec3 base = mix(deep, tint*0.94, smoothstep(-0.95, 0.0, h - shade));
  base = mix(base, light, 0.52*front*smoothstep(-0.45, 0.21, h + shade + 0.16));
  vec3 col = mix(base, sky, density);
  col = mix(col, deep, 0.44*(1.0-front));
  float layer = 1.0 - smoothstep(0.0, 0.21, abs(fold + 0.07*vapor));
  col = mix(col, light, layer*(0.035 + 0.20*beam));

  vec3 keyDir = normalize(vec3(-0.50, 0.58, 0.64) + vec3(cursor*0.14, 0.0));
  float key = dot(vec3(p, z), keyDir);
  float fill = smoothstep(-0.12, 0.98, dot(p, vec2(0.76, -0.65)));
  float rim = arc*arc;
  float diffuse = smoothstep(-0.18, 0.88, key + 0.10*shade);
  col *= 0.23 + 0.85*diffuse;
  col = mix(col, mist, 0.18*smoothstep(0.62, 1.0, key + 0.11*shade));
  col += tint * fill * (0.17 + 0.65*arc);
  col = mix(col, light, rim*(0.2 + 0.46*fill + 0.52*smoothstep(-0.31, 0.65, key)));
  col = pow(max(col, vec3(0.001)), vec3(1.0 / max(0.01, intensity)));
  col += (grain(gl_FragCoord.xy) - 0.5) * 0.068 * (1.0-small);
  color = vec4(clamp(col, 0.0, 1.0) * coverage, coverage);
}`;

  const VERTEX = `#version 300 es
void main(){
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

  function createProgram(gl) {
    const program = gl.createProgram();
    if (!program) return null;
    const attach = (type, source) => {
      const shader = gl.createShader(type);
      if (!shader) return;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
      gl.deleteShader(shader);
    };
    attach(gl.VERTEX_SHADER, VERTEX);
    attach(gl.FRAGMENT_SHADER, FRAGMENT);
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program);
      return null;
    }
    gl.useProgram(program);
    return program;
  }

  function hexToRgb(hex) {
    const raw = String(hex || "#2852f5").replace("#", "");
    const full = raw.length === 3 ? Array.from(raw, (c) => c + c).join("") : raw;
    const n = parseInt(full, 16);
    if (Number.isNaN(n)) return [0.157, 0.322, 0.961];
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
  }

  window.createSignalOrb = function createSignalOrb(container, options = {}) {
    if (!container) return null;

    const opts = {
      state: options.state || "idle",
      level: typeof options.level === "number" ? options.level : null,
      color: options.color || "#2852f5",
      highlight: options.highlight || "#7ec9ff",
      speed: typeof options.speed === "number" ? options.speed : 1,
      intensity: typeof options.intensity === "number" ? options.intensity : 1,
      sensitivity: typeof options.sensitivity === "number" ? options.sensitivity : 1,
      followPointer: options.followPointer !== false,
      paused: Boolean(options.paused),
    };

    const glowEl = container.querySelector(".signal-orb__glow");
    const canvas = container.querySelector(".signal-orb__surface");
    if (!canvas) return null;

    const applyCssVars = () => {
      container.style.setProperty("--so-low", opts.color);
      container.style.setProperty("--so-high", opts.highlight);
      if (glowEl) {
        const glowOn = opts.state === "listening" || opts.state === "speaking";
        glowEl.style.opacity = glowOn ? (opts.state === "speaking" ? "0.85" : "1") : "0";
      }
      container.dataset.orbState = opts.state;
    };
    applyCssVars();

    const gl = canvas.getContext("webgl2", { antialias: false, depth: false, alpha: true, premultipliedAlpha: true });
    if (!gl) {
      // Graceful CSS radial-gradient fallback if WebGL2 is unavailable
      return {
        setState(next) { opts.state = next; applyCssVars(); },
        setLevel(v) { opts.level = typeof v === "number" ? v : null; },
        setColors(c, h) { if (c) opts.color = c; if (h) opts.highlight = h; applyCssVars(); },
        setPaused(p) { opts.paused = Boolean(p); },
        destroy() {},
      };
    }

    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    let visible = true;
    let frame = 0;
    let previous = 0;
    let time = 0;
    let x = 0, y = 0, px = 0, py = 0;
    let program = null;
    let uniforms = {};

    let velocity = RATES[opts.state] ?? RATES.thinking;
    let listening = Number(opts.state === "listening");
    let thinking = Number(opts.state === "thinking");
    let speaking = Number(opts.state === "speaking");
    let energy = 0;

    let targetTint = hexToRgb(opts.color);
    let targetLight = hexToRgb(opts.highlight);
    let curTint = targetTint.slice();
    let curLight = targetLight.slice();

    let lastState = opts.state;
    let lastLevel = opts.level;

    const stop = () => {
      if (frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      previous = 0;
    };

    const paint = (now) => {
      frame = 0;
      if (!visible || !program) return;

      const still = media.matches || opts.paused;
      const dt = previous ? Math.min(0.05, (now - previous) / 1000) : 0.016;
      const freeze = opts.paused && previous !== 0 && lastState === opts.state && lastLevel === opts.level;
      const k = still ? Number(!freeze) : 1 - Math.exp(-dt * 7.5);
      const ck = still ? 1 : 1 - Math.exp(-dt * 4.2);

      previous = now;
      lastState = opts.state;
      lastLevel = opts.level;

      velocity += ((RATES[opts.state] ?? RATES.thinking) - velocity) * k;
      listening += (Number(opts.state === "listening") - listening) * k;
      thinking += (Number(opts.state === "thinking") - thinking) * k;
      speaking += (Number(opts.state === "speaking") - speaking) * k;

      const speech = 0.16 + 0.68 * Math.abs(Math.sin(8 * time) * Math.sin(5.4 * time + 0.72));
      const signal = opts.level !== null
        ? opts.level
        : speaking * speech + listening * (0.24 + 0.15 * Math.sin(time * 5));
      const amplitude = Math.max(0, Math.min(1, signal * opts.sensitivity));

      if (!freeze) energy += (amplitude - energy) * (still ? 1 : 1 - Math.exp(-dt * 16));
      if (!still) time += dt * velocity * opts.speed;

      px += ((opts.followPointer && !still ? x : 0) - px) * k;
      py += ((opts.followPointer && !still ? y : 0) - py) * k;

      for (let i = 0; i < 3; i += 1) {
        curTint[i] += (targetTint[i] - curTint[i]) * ck;
        curLight[i] += (targetLight[i] - curLight[i]) * ck;
      }

      if (glowEl && (opts.state === "listening" || opts.state === "speaking")) {
        const s = 1 + energy * 0.14;
        glowEl.style.transform = `scale(${s.toFixed(3)})`;
      } else if (glowEl) {
        glowEl.style.transform = "scale(1)";
      }

      gl.uniform1f(uniforms.time, time);
      gl.uniform1f(uniforms.intensity, opts.intensity);
      gl.uniform3fv(uniforms.tint, curTint);
      gl.uniform3fv(uniforms.light, curLight);
      gl.uniform2f(uniforms.cursor, px, py);
      gl.uniform4f(uniforms.motion, energy, listening, thinking, speaking);
      gl.drawArrays(gl.TRIANGLES, 0, 3);

      if (!still) frame = requestAnimationFrame(paint);
    };

    const sync = () => {
      if (!program) return;
      if (visible && !frame) frame = requestAnimationFrame(paint);
    };

    const resize = () => {
      if (!program) return;
      const cssSize = canvas.clientWidth || 204;
      const density = cssSize < 100 ? 3 : Math.min(window.devicePixelRatio || 1, 2);
      const width = Math.max(1, Math.min(900, Math.round(cssSize * density)));
      canvas.width = width;
      canvas.height = width;
      gl.viewport(0, 0, width, width);
      gl.uniform2f(uniforms.resolution, width, cssSize);
      sync();
    };

    const init = () => {
      program = createProgram(gl);
      if (!program) return;
      uniforms = {};
      ["time", "intensity", "resolution", "tint", "light", "cursor", "motion"].forEach((name) => {
        uniforms[name] = gl.getUniformLocation(program, name);
      });
      resize();
      canvas.dataset.ready = "";
    };

    const onLost = (e) => {
      e.preventDefault();
      stop();
      program = null;
      delete canvas.dataset.ready;
    };

    const onMove = (e) => {
      if (!opts.followPointer || media.matches) return;
      const rect = container.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      y = 1 - ((e.clientY - rect.top) / rect.height) * 2;
    };

    const onLeave = () => { x = 0; y = 0; };

    const resizeObserver = new ResizeObserver(resize);
    const visibility = new IntersectionObserver((entries) => {
      visible = entries[entries.length - 1].isIntersecting;
      if (visible) sync();
      else stop();
    });

    init();
    resizeObserver.observe(canvas);
    visibility.observe(container);
    media.addEventListener("change", sync);
    canvas.addEventListener("webglcontextlost", onLost);
    canvas.addEventListener("webglcontextrestored", init);
    container.addEventListener("pointermove", onMove);
    container.addEventListener("pointerleave", onLeave);

    return {
      setState(next) {
        opts.state = RATES[next] !== undefined ? next : "idle";
        applyCssVars();
        sync();
      },
      setLevel(val) {
        opts.level = typeof val === "number" && Number.isFinite(val) ? val : null;
        sync();
      },
      setColors(color, highlight) {
        if (color) {
          opts.color = color;
          targetTint = hexToRgb(color);
        }
        if (highlight) {
          opts.highlight = highlight;
          targetLight = hexToRgb(highlight);
        }
        applyCssVars();
        sync();
      },
      setPaused(p) {
        opts.paused = Boolean(p);
        sync();
      },
      destroy() {
        stop();
        resizeObserver.disconnect();
        visibility.disconnect();
        media.removeEventListener("change", sync);
        canvas.removeEventListener("webglcontextlost", onLost);
        canvas.removeEventListener("webglcontextrestored", init);
        container.removeEventListener("pointermove", onMove);
        container.removeEventListener("pointerleave", onLeave);
        if (program) {
          gl.useProgram(null);
          gl.deleteProgram(program);
          program = null;
        }
      },
    };
  };
})(window);
