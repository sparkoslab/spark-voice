// SparkFX: a WebGL liquid-glass plasma orb (white-hot core, 14 tapered lightning spikes,
// branch arcs, and glass-trapped plasma splash) with automatic 2D starburst fallback.
// Keeps the exact Bubble API (mode, level, frames, cut()) driven by real mic/speech loudness.
"use strict";
const Bubble = (() => {
  const cv = document.getElementById("orb");
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const b = { mode: "idle", level: 0, frames: 0 };

  const FS = `precision highp float;varying vec2 uv;uniform float t,e,pulse,glass;
  float hh(float x){return fract(sin(x*127.1)*43758.5453);}
  float n1(float x){float i=floor(x),f=fract(x);f=f*f*(3.-2.*f);return mix(hh(i),hh(i+1.),f);}
  float wrapA(float a){return mod(a+3.14159265,6.2831853)-3.14159265;}
  void main(){
    float Z=glass>.5?.72:1.; vec2 q=uv*Z; float r=length(q), ang=atan(q.y,q.x); float Rg=.965*Z;
    vec3 col=vec3(0.); float al=0.; float splash=0.;
    float tick=floor(t*11.);
    for(int k=0;k<14;k++){
      float fk=float(k);
      float base=fk*.44879895+.16*sin(t*.31+fk*1.7)+.09*sin(t*.73+fk*4.1);
      float bend=(.9*sin(t*.57+fk*2.3)+.5*sin(t*1.31+fk*5.9))*(.5+.5*e);
      float rate=1.3+2.2*hh(fk*5.3), ph=t*rate*(.7+.6*e)+hh(fk*2.9)*9.;
      float k0=floor(ph), fr=fract(ph); fr=fr*fr*(3.-2.*fr);
      float a0=hh(fk*13.1+k0*1.731), a1=hh(fk*13.1+(k0+1.)*1.731);
      float target=mix(pow(a0,1.6),pow(a1,1.6),fr);
      float flick=.85+.15*hh(fk*3.1+tick)+.25*pulse*hh(fk+tick*.7);
      float L=(.22+.78*target)*flick*(.6+.4*e);
      if(glass>.5){ float hit=smoothstep(Rg*.86,Rg*1.05,L*1.15);
        splash+=hit*exp(-pow(abs(wrapA(ang-base))/(.12+.12*e+.3*pulse),2.))*exp(-abs(r-Rg)/(.03+.03*e+.04*pulse));
        L=min(L*1.15,Rg)/1.15*(1.+.15*hit); }
      float x=r/L; if(x>1.15) continue;
      float jit=smoothstep(.04,.2,r);
      float jag=((n1(r*9.-t*9.+fk*5.)-.5)*.035+(n1(r*34.+t*31.+fk*11.)-.5)*.012)*jit*(.5+.7*e)*(.3+x);
      float d=abs(wrapA(ang-base-jag/max(r,.02)-bend*r*r*.9))*r;
      float w=.075*pow(max(1.-x,0.),1.15)*(.85+.3*e)+.002;
      float spike=smoothstep(w,w*.62,d)*smoothstep(1.08,.9,x);
      float hot=exp(-d*d/(w*w*.035+1e-6))*max(1.-x*.85,0.);
      float glow=(exp(-d/(.012+.02*x))*.6+exp(-d/(.05+.05*x))*.3+exp(-d/(.16))*.12)*max(1.-x,0.);
      vec3 c=mix(vec3(.10,.55,1.),vec3(.95,.99,1.),clamp(hot*1.3,0.,1.))*(.35+.65*pow(max(1.-x,0.),.7));
      col+=c*spike*.8+mix(vec3(.08,.6,1.),vec3(.04,.36,.92),smoothstep(.15,.6,d/max(L,.05)))*glow*1.2; al=max(al,max(spike,glow*.8));
      if(mod(fk,3.)<.5){
        float r0=L*(.35+.15*hh(fk+tick*.37)); float side=hh(fk*7.+tick)>.5?1.:-1.;
        float L2=L*.42; float x2=(r-r0)/L2;
        if(x2>0.&&x2<1.){
          float jag2=(n1(r*30.+t*21.+fk)-.5)*.02;
          float d2=abs(wrapA(ang-base-jag/max(r,.02)-side*(.22*x2)-jag2/max(r,.02)))*r;
          float w2=.012*(1.-x2)+.0018; float b2=smoothstep(w2,w2*.3,d2)*(1.-x2);
          col+=mix(vec3(.2,.75,1.),vec3(.9,.98,1.),b2)*b2; al=max(al,b2);
        }
      }
    }
    float coreR=.05+.012*e+.02*pulse+.006*sin(t*23.);
    float core=exp(-r*r/(coreR*coreR));
    float bloom=exp(-r/(.09+.05*e))*(.55+.35*e);
    col+=vec3(1.)*core*1.4+vec3(.3,.8,1.)*bloom;
    al=max(al,max(core,bloom*.85));
    if(glass>.5){ float talk=smoothstep(.08,.6,pulse); splash*=talk; float band=exp(-abs(r-Rg)/.028)*(.35*pulse)*talk;
      col+=vec3(.6,.93,1.)*splash*1.7+vec3(.15,.6,1.)*(band+splash*.5); al=max(al,min(1.,splash*1.3+band));
      float edge=smoothstep(Rg+.004,Rg-.006,r); col*=edge; al*=edge; }
    float shimmer=.92+.08*hh(floor(t*48.))+.04*sin(t*90.);
    col*=shimmer;
    if(glass>.5){ float hz=n1(ang*2.+t*.15)*.5+n1(r*6.-t*.4)*.5;
      float haze=exp(-r/(.32+.15*e))*(.10+.12*e+.2*pulse)*(.6+.4*hz)*smoothstep(Rg,Rg-.06,r);
      col+=vec3(.06,.4,.85)*haze; al=max(al,haze*.9); }
    col+=(hh(dot(gl_FragCoord.xy,vec2(.13,.71))+t)-.5)*.018;
    col=col/(1.+col*.25);
    gl_FragColor=vec4(col*min(al,1.),min(al,1.));
  }`;
  const VS = "attribute vec2 p;varying vec2 uv;void main(){uv=p;gl_Position=vec4(p,0.,1.);}";

  let gl = cv.getContext("webgl", { premultipliedAlpha: true, alpha: true, antialias: true });
  let U = null;
  function initGL() {
    if (!gl || gl.isContextLost()) return false;
    const sh = (tp, src) => { const o = gl.createShader(tp); gl.shaderSource(o, src); gl.compileShader(o); return o; };
    const pr = gl.createProgram();
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, VS));
    gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FS));
    gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) return false;
    gl.useProgram(pr);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(pr, "p");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    U = {
      t: gl.getUniformLocation(pr, "t"),
      e: gl.getUniformLocation(pr, "e"),
      pulse: gl.getUniformLocation(pr, "pulse"),
      glass: gl.getUniformLocation(pr, "glass"),
    };
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    return true;
  }

  let glReady = gl ? initGL() : false;
  let ctx2 = glReady ? null : cv.getContext("2d");
  const TARGET = { idle: 0.42, listening: 0.88, thinking: 0.78, speaking: 1.0 };
  let energy = 0.42, lv = 0, flash = 0, t = Math.random() * 50, last = 0, running = false;

  function size() {
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(256, Math.round((cv.clientWidth || 320) * dpr));
    const h = Math.max(256, Math.round((cv.clientHeight || 320) * dpr));
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
    if (glReady && gl && !gl.isContextLost()) gl.viewport(0, 0, cv.width, cv.height);
  }

  function draw2D(pulse) {
    if (!ctx2) return;
    const w = cv.width, h = cv.height, cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.44;
    ctx2.clearRect(0, 0, w, h);
    ctx2.save();
    ctx2.globalCompositeOperation = "lighter";
    const g = ctx2.createRadialGradient(cx, cy, 0, cx, cy, R * (0.45 + 0.35 * energy));
    g.addColorStop(0, "rgba(255,255,255,0.95)");
    g.addColorStop(0.25, "rgba(95,215,255,0.65)");
    g.addColorStop(1, "rgba(10,90,220,0)");
    ctx2.fillStyle = g;
    ctx2.beginPath(); ctx2.arc(cx, cy, R, 0, Math.PI * 2); ctx2.fill();
    for (let k = 0; k < 14; k++) {
      const base = k * 0.4488 + 0.18 * Math.sin(t * 0.5 + k * 1.7);
      const len = R * (0.42 + 0.52 * ((Math.sin(t * (1.8 + k * 0.21) + k) + 1) / 2)) * (0.65 + 0.35 * energy + 0.25 * pulse);
      ctx2.beginPath();
      ctx2.moveTo(cx, cy);
      for (let s = 1; s <= 5; s++) {
        const f = s / 5, j = Math.sin(t * 14 + k * 3 + s * 2) * R * 0.04 * f;
        ctx2.lineTo(cx + Math.cos(base) * len * f - Math.sin(base) * j, cy + Math.sin(base) * len * f + Math.cos(base) * j);
      }
      ctx2.strokeStyle = `rgba(80,210,255,${0.55 * energy})`; ctx2.lineWidth = Math.max(1.5, R * 0.07); ctx2.lineCap = "round"; ctx2.stroke();
      ctx2.strokeStyle = `rgba(235,252,255,${0.92 * energy})`; ctx2.lineWidth = Math.max(1, R * 0.03); ctx2.stroke();
    }
    ctx2.restore();
  }

  function draw(now) {
    if (document.hidden) { running = false; return; }
    requestAnimationFrame(draw);
    const calm = b.mode === "idle" && lv < 0.01 && flash < 0.01;
    if (last && now - last < (calm || reduce ? 95 : 15)) return;
    const dt = last ? Math.min(0.05, (now - last) / 1000) : 0.016;
    last = now;
    b.frames++;
    const want = TARGET[b.mode] || 0.42;
    lv += (Math.min(1, b.level) - lv) * Math.min(1, dt * (b.level > lv ? 20 : 7));
    flash *= Math.pow(0.04, dt);
    energy += (Math.min(1, want + lv * 0.4 + flash * 0.35) - energy) * Math.min(1, dt * 6);
    t += dt * (reduce ? 0.2 : 1) * (b.mode === "thinking" ? 1.45 : b.mode === "speaking" ? 1.15 : 0.85);
    const pulse = b.mode === "speaking"
      ? Math.max(lv, Math.max(0, Math.sin(t * 7.0) * 0.55 + Math.sin(t * 17.3) * 0.35))
      : b.mode === "listening"
        ? Math.max(lv, 0.32 + 0.22 * Math.sin(t * 5.0))
        : Math.max(lv, flash);
    size();
    if (glReady && gl && U && !gl.isContextLost()) {
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform1f(U.t, t);
      gl.uniform1f(U.e, energy);
      gl.uniform1f(U.pulse, pulse);
      gl.uniform1f(U.glass, 1.0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    } else {
      draw2D(pulse);
    }
  }

  const go = () => { if (!running && !document.hidden) { running = true; last = performance.now(); requestAnimationFrame(draw); } };
  document.addEventListener("visibilitychange", go);
  go();
  b.cut = () => { flash = 1; };
  return b;
})();
