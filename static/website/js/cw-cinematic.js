(() => {
  "use strict";

  const canvas = document.querySelector("[data-cw-cinematic]");
  const hero = canvas?.closest(".cw-hero");
  if (!canvas || !hero) return;

  const gl = canvas.getContext("webgl", {
    alpha: true,
    antialias: false,
    depth: false,
    powerPreference: "low-power",
    preserveDrawingBuffer: false,
  });
  if (!gl) return;

  const vertexSource = `
    attribute vec2 aPosition;
    void main() {
      gl_Position = vec4(aPosition, 0.0, 1.0);
    }
  `;

  const fragmentSource = `
    precision mediump float;
    uniform vec2 uResolution;
    uniform float uTime;

    float hash21(vec2 p) {
      p = fract(p * vec2(123.34, 456.21));
      p += dot(p, p + 45.32);
      return fract(p.x * p.y);
    }

    float sdRoundBox(vec3 p, vec3 b, float r) {
      vec3 q = abs(p) - b;
      return length(max(q, 0.0)) + min(max(q.x, max(q.y, q.z)), 0.0) - r;
    }

    float sdTorus(vec3 p, vec2 t) {
      return length(vec2(length(p.xy) - t.x, p.z)) - t.y;
    }

    float sdSphere(vec3 p, float r) {
      return length(p) - r;
    }

    vec3 rotateY(vec3 p, float angle) {
      float c = cos(angle);
      float s = sin(angle);
      return vec3(c * p.x - s * p.z, p.y, s * p.x + c * p.z);
    }

    float scene(vec3 p, out float material) {
      float aspect = uResolution.x / max(uResolution.y, 1.0);
      float centerX = min(0.61, aspect * 0.33);
      p.x -= centerX;
      p.x -= sin(uTime * 0.24) * 0.025;
      p = rotateY(p, 0.12 + sin(uTime * 0.2) * 0.045);

      float d = sdRoundBox(p - vec3(0.0, -0.04, 0.0), vec3(0.68, 0.91, 0.45), 0.085);
      material = 1.0;

      float control = sdRoundBox(p - vec3(0.0, 0.68, 0.455), vec3(0.55, 0.105, 0.035), 0.035);
      if (control < d) { d = control; material = 2.0; }

      float door = sdTorus(p - vec3(0.0, -0.12, 0.45), vec2(0.455, 0.073));
      if (door < d) { d = door; material = 3.0; }

      float innerRim = sdTorus(p - vec3(0.0, -0.12, 0.465), vec2(0.365, 0.026));
      if (innerRim < d) { d = innerRim; material = 5.0; }

      float glass = sdSphere(p - vec3(0.0, -0.12, 0.39), 0.335);
      if (glass < d) { d = glass; material = 4.0; }

      float knob = sdSphere(p - vec3(0.425, 0.68, 0.497), 0.065);
      if (knob < d) { d = knob; material = 6.0; }

      float display = sdRoundBox(p - vec3(-0.33, 0.68, 0.497), vec3(0.105, 0.045, 0.012), 0.018);
      if (display < d) { d = display; material = 7.0; }

      return d;
    }

    vec3 estimateNormal(vec3 p) {
      float material;
      float e = 0.0018;
      vec3 n = vec3(
        scene(p + vec3(e, 0.0, 0.0), material) - scene(p - vec3(e, 0.0, 0.0), material),
        scene(p + vec3(0.0, e, 0.0), material) - scene(p - vec3(0.0, e, 0.0), material),
        scene(p + vec3(0.0, 0.0, e), material) - scene(p - vec3(0.0, 0.0, e), material)
      );
      return normalize(n);
    }

    vec3 shade(vec3 p, vec3 rd, float material) {
      vec3 n = estimateNormal(p);
      vec3 viewDir = normalize(-rd);
      vec3 keyDir = normalize(vec3(-0.52, 0.72, 0.82));
      vec3 blueDir = normalize(vec3(0.78, 0.18, 0.62));
      vec3 base = vec3(0.32, 0.43, 0.54);
      float metallic = 0.72;

      if (material > 1.5 && material < 2.5) base = vec3(0.12, 0.2, 0.29);
      if (material > 2.5 && material < 3.5) base = vec3(0.78, 0.53, 0.2);
      if (material > 3.5 && material < 4.5) { base = vec3(0.07, 0.24, 0.37); metallic = 0.24; }
      if (material > 4.5 && material < 5.5) base = vec3(0.52, 0.68, 0.77);
      if (material > 5.5 && material < 6.5) base = vec3(0.95, 0.61, 0.18);
      if (material > 6.5) { base = vec3(0.13, 0.78, 0.91); metallic = 0.2; }

      float key = max(dot(n, keyDir), 0.0);
      float blue = max(dot(n, blueDir), 0.0);
      float fresnel = pow(1.0 - max(dot(n, viewDir), 0.0), 3.0);
      vec3 reflected = reflect(-keyDir, n);
      float specular = pow(max(dot(reflected, viewDir), 0.0), mix(26.0, 72.0, metallic));
      float edge = pow(max(dot(n, normalize(vec3(0.7, 0.15, 0.6))), 0.0), 7.0);
      vec3 color = base * (0.17 + key * 0.76 + blue * vec3(0.12, 0.27, 0.48));
      color += specular * vec3(0.78, 0.91, 1.0) * (0.3 + metallic * 0.55);
      color += fresnel * vec3(0.09, 0.28, 0.5) * 0.42;
      color += edge * vec3(0.12, 0.42, 0.69) * 0.22;
      if (material > 2.5 && material < 3.5) color += specular * vec3(0.42, 0.2, 0.03);
      if (material > 3.5 && material < 4.5) color += vec3(0.06, 0.24, 0.38) * (0.5 + fresnel);
      return color;
    }

    void main() {
      vec2 uv = (gl_FragCoord.xy - 0.5 * uResolution) / max(uResolution.y, 1.0);
      vec3 ro = vec3(0.0, 0.04, 4.3);
      vec3 rd = normalize(vec3(uv.x, uv.y, -1.72));
      float travel = 0.0;
      float material = 0.0;
      bool hit = false;

      for (int i = 0; i < 64; i++) {
        vec3 p = ro + rd * travel;
        float d = scene(p, material);
        if (d < 0.0025) { hit = true; break; }
        travel += max(d * 0.78, 0.003);
        if (travel > 7.2) break;
      }

      vec3 color = vec3(0.012, 0.06, 0.13);
      float alpha = 0.24;
      float horizon = exp(-abs(uv.y + 0.43) * 3.1);
      color += vec3(0.015, 0.12, 0.21) * horizon;

      float beamX = -0.82 + mod(uTime * 0.055, 2.1);
      float beam = exp(-pow((uv.x - beamX) * 18.0, 2.0)) * smoothstep(-0.8, 0.5, uv.y);
      color += beam * vec3(0.035, 0.22, 0.32);

      float aspect = uResolution.x / max(uResolution.y, 1.0);
      vec2 machineCenter = vec2(min(0.61, aspect * 0.33), -0.04);
      float radius = length(uv - machineCenter);
      float pulseAge = mod(uTime, 10.0);
      float pulseRadius = pulseAge * 0.115;
      float pulse = exp(-pow((radius - pulseRadius) * 25.0, 2.0)) * smoothstep(0.12, 0.8, pulseAge);
      color += pulse * vec3(0.015, 0.13, 0.19);

      for (int i = 0; i < 22; i++) {
        float fi = float(i);
        vec2 cell = vec2(fi * 17.13 + 4.7, fi * 31.71 + 9.2);
        vec2 point = vec2(hash21(cell), hash21(cell.yx + 13.0));
        point = (point - 0.5) * vec2(aspect * 2.7, 1.7);
        point.y += sin(uTime * (0.1 + hash21(cell) * 0.16) + fi) * 0.08;
        float radius2 = dot(uv - point, uv - point);
        float glow = exp(-radius2 * (620.0 + mod(fi, 4.0) * 90.0));
        color += glow * vec3(0.18, 0.49, 0.72) * (0.16 + 0.14 * sin(uTime * 0.6 + fi));
      }

      if (hit) {
        vec3 p = ro + rd * travel;
        color = shade(p, rd, material);
        alpha = 0.94;
      } else {
        alpha += beam * 0.16 + pulse * 0.12;
      }

      gl_FragColor = vec4(color, clamp(alpha, 0.0, 0.95));
    }
  `;

  const compileShader = (type, source) => {
    const shader = gl.createShader(type);
    if (!shader) return null;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      gl.deleteShader(shader);
      return null;
    }
    return shader;
  };

  const vertexShader = compileShader(gl.VERTEX_SHADER, vertexSource);
  const fragmentShader = compileShader(gl.FRAGMENT_SHADER, fragmentSource);
  if (!vertexShader || !fragmentShader) return;

  const program = gl.createProgram();
  if (!program) return;
  gl.attachShader(program, vertexShader);
  gl.attachShader(program, fragmentShader);
  gl.linkProgram(program);
  gl.deleteShader(vertexShader);
  gl.deleteShader(fragmentShader);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    gl.deleteProgram(program);
    return;
  }

  const buffer = gl.createBuffer();
  if (!buffer) {
    gl.deleteProgram(program);
    return;
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(
    gl.ARRAY_BUFFER,
    new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]),
    gl.STATIC_DRAW,
  );

  gl.useProgram(program);
  const position = gl.getAttribLocation(program, "aPosition");
  const resolution = gl.getUniformLocation(program, "uResolution");
  const time = gl.getUniformLocation(program, "uTime");
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const mobile = window.matchMedia("(max-width: 699px)");
  let frame = 0;
  let lastFrame = 0;
  let startTime = 0;
  let visible = false;
  let disposed = false;
  const frameInterval = () => mobile.matches ? 50 : 40;

  const draw = (now) => {
    if (disposed || !visible || document.hidden) return;
    if (reduceMotion.matches) {
      gl.uniform1f(time, 0.0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      return;
    }
    if (now - lastFrame >= frameInterval()) {
      if (!startTime) startTime = now;
      lastFrame = now;
      gl.uniform1f(time, (now - startTime) / 1000);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    frame = window.requestAnimationFrame(draw);
  };

  const render = () => {
    if (disposed) return;
    const rect = hero.getBoundingClientRect();
    const pixelRatio = Math.min(window.devicePixelRatio || 1, mobile.matches ? 0.6 : 0.78);
    const width = Math.max(1, Math.min(1600, Math.round(rect.width * pixelRatio)));
    const height = Math.max(1, Math.min(980, Math.round(rect.height * pixelRatio)));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
      gl.viewport(0, 0, width, height);
      gl.uniform2f(resolution, width, height);
    }
    if (reduceMotion.matches) {
      gl.uniform1f(time, 0.0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
  };

  const setVisible = (nextVisible) => {
    visible = nextVisible;
    if (!visible || document.hidden || reduceMotion.matches) {
      window.cancelAnimationFrame(frame);
      frame = 0;
      if (visible && reduceMotion.matches) render();
      return;
    }
    if (!frame) frame = window.requestAnimationFrame(draw);
  };

  const resizeObserver = "ResizeObserver" in window ? new ResizeObserver(render) : null;
  resizeObserver?.observe(hero);
  if (!resizeObserver) window.addEventListener("resize", render, { passive: true });

  const visibilityObserver = "IntersectionObserver" in window
    ? new IntersectionObserver((entries) => {
      setVisible(Boolean(entries[0]?.isIntersecting));
    }, { threshold: 0 })
    : null;
  if (visibilityObserver) visibilityObserver.observe(hero);
  else setVisible(true);

  const onMotionChange = () => {
    if (reduceMotion.matches) setVisible(visible);
    else if (visible) setVisible(true);
  };
  if (typeof reduceMotion.addEventListener === "function") {
    reduceMotion.addEventListener("change", onMotionChange);
  } else {
    reduceMotion.addListener(onMotionChange);
  }

  const onVisibilityChange = () => setVisible(visible);
  document.addEventListener("visibilitychange", onVisibilityChange);
  const onContextLost = () => {
    window.cancelAnimationFrame(frame);
    frame = 0;
    hero.removeAttribute("data-cinematic-ready");
  };
  canvas.addEventListener("webglcontextlost", onContextLost, false);

  window.addEventListener("pagehide", () => {
    disposed = true;
    window.cancelAnimationFrame(frame);
    resizeObserver?.disconnect();
    visibilityObserver?.disconnect();
    document.removeEventListener("visibilitychange", onVisibilityChange);
    gl.deleteBuffer(buffer);
    gl.deleteProgram(program);
  }, { once: true });

  render();
  hero.setAttribute("data-cinematic-ready", "");
})();
