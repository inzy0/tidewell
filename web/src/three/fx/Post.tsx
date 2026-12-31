// The lens and the grade. Order matters: AO and outlines on scene-linear colour, then bloom and
// lens effects, then AgX tone mapping, then the grade, then glass and film (aberration, vignette, grain).
import { forwardRef, useMemo, useRef } from "react";
import { useFrame } from "@react-three/fiber";
import {
  Bloom, ChromaticAberration, DepthOfField, EffectComposer, GodRays, N8AO, Noise, Outline, ToneMapping, Vignette,
} from "@react-three/postprocessing";
import { BlendFunction, Effect, KernelSize, ToneMappingMode, type DepthOfFieldEffect } from "postprocessing";
import * as THREE from "three";
import { stage, type Quality, type SceneName } from "../store";

// ---- colour grade: lift / gamma / gain with split toning (teal shadows, amber highlights) ----
const GRADE = /* glsl */ `
uniform vec3 lift; uniform vec3 gamma; uniform vec3 gain;
uniform vec3 shadowTint; uniform vec3 highlightTint; uniform float splitAmount; uniform float saturation; uniform float contrast;
void mainImage(const in vec4 inputColor, const in vec2 uv, out vec4 outputColor) {
  vec3 c = clamp(inputColor.rgb, 0.0, 1.0);
  c = pow(max(vec3(0.0), gain * (c + lift * (1.0 - c))), 1.0 / gamma);
  float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
  vec3 tint = mix(shadowTint, highlightTint, smoothstep(0.15, 0.85, l));
  c = mix(c, c * tint * 2.0, splitAmount * (1.0 - abs(l - 0.5)));
  c = mix(vec3(l), c, saturation);
  c = clamp((c - 0.42) * contrast + 0.42, 0.0, 1.0);
  outputColor = vec4(c, inputColor.a);
}`;

class ColorGradeEffect extends Effect {
  constructor() {
    super("ColorGrade", GRADE, {
      blendFunction: BlendFunction.NORMAL,
      uniforms: new Map<string, THREE.Uniform>([
        ["lift", new THREE.Uniform(new THREE.Vector3(0.0, 0.012, 0.02))],
        ["gamma", new THREE.Uniform(new THREE.Vector3(1.0, 1.01, 1.02))],
        ["gain", new THREE.Uniform(new THREE.Vector3(1.04, 1.0, 0.97))],
        ["shadowTint", new THREE.Uniform(new THREE.Vector3(0.43, 0.52, 0.56))],
        ["highlightTint", new THREE.Uniform(new THREE.Vector3(0.56, 0.5, 0.42))],
        ["splitAmount", new THREE.Uniform(0.22)],
        ["saturation", new THREE.Uniform(1.12)],
        ["contrast", new THREE.Uniform(1.14)],
      ]),
    });
  }
}

const ColorGrade = forwardRef<ColorGradeEffect>(function ColorGrade(_, ref) {
  const effect = useMemo(() => new ColorGradeEffect(), []);
  return <primitive ref={ref} object={effect} dispose={null} />;
});

export function Post({ quality, scene, sun }: { quality: Quality; scene: SceneName; sun: THREE.Mesh | null }) {
  const dof = useRef<DepthOfFieldEffect>(null);
  useFrame(() => { if (dof.current?.target) dof.current.target.copy(stage.focusPoint); });
  const cine = quality === "cinematic", light = quality === "light";

  return (
    <EffectComposer multisampling={0} enableNormalPass={false} autoClear={false}>
      <>
        {!light && <N8AO aoRadius={scene === "studio" ? 0.9 : 0.6} intensity={scene === "studio" ? 2.6 : 1.6} distanceFalloff={0.6} halfRes={!cine} quality={cine ? "high" : "medium"} color="#04090C" />}
        <Outline blur edgeStrength={3.2} pulseSpeed={0} visibleEdgeColor={0xe9a23b} hiddenEdgeColor={0x1f3a46} kernelSize={KernelSize.SMALL} xRay={false} />
        {scene === "world" && sun && !light && (
          <GodRays sun={sun} samples={cine ? 70 : 40} density={0.94} decay={0.93} weight={0.38} exposure={0.42} clampMax={1} blur kernelSize={KernelSize.SMALL} />
        )}
        {cine && <DepthOfField ref={dof} target={[0, 0.2, 0]} worldFocusRange={scene === "world" ? 5 : 3.5} bokehScale={scene === "world" ? 2.4 : 3.2} />}
        <Bloom mipmapBlur intensity={light ? 0.35 : 0.65} luminanceThreshold={0.82} luminanceSmoothing={0.2} radius={0.72} />
        <ToneMapping mode={ToneMappingMode.AGX} />
        <ColorGrade />
        {!light && <ChromaticAberration offset={new THREE.Vector2(0.0006, 0.0004)} radialModulation modulationOffset={0.35} />}
        <Vignette offset={0.28} darkness={scene === "studio" ? 0.72 : 0.5} />
        <Noise premultiply blendFunction={BlendFunction.SOFT_LIGHT} opacity={light ? 0.14 : 0.22} />
      </>
    </EffectComposer>
  );
}
