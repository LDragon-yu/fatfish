import { useEffect, useMemo, useRef, useState } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Line, OrbitControls, Stars } from "@react-three/drei";
import { Bloom, EffectComposer } from "@react-three/postprocessing";
import * as THREE from "three";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";
import {
  ActivationResult,
  GraphCluster,
  GraphData,
  GraphLink,
  GraphNode,
  LayoutMap,
  MemoryType,
  TYPE_META,
} from "../graph/types";

type SceneProps = {
  graph: GraphData;
  layout: LayoutMap;
  activation: ActivationResult;
  selectedId: string | null;
  focusId: string | null;
  hoveredId: string | null;
  activeTypes: Set<MemoryType>;
  showKeywords: boolean;
  onSelect: (id: string | null) => void;
  onHover: (id: string | null) => void;
  onLabelProject: (labels: { id: string; x: number; y: number; visible: boolean }[]) => void;
  homeDistance?: number;
};

const GLOW_TEXTURE = (() => {
  const size = 128;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d")!;
  const gradient = ctx.createRadialGradient(
    size / 2,
    size / 2,
    0,
    size / 2,
    size / 2,
    size / 2,
  );
  gradient.addColorStop(0, "rgba(255,255,255,1)");
  gradient.addColorStop(0.12, "rgba(255,255,255,0.95)");
  gradient.addColorStop(0.35, "rgba(255,255,255,0.35)");
  gradient.addColorStop(0.7, "rgba(255,255,255,0.06)");
  gradient.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, size, size);
  const texture = new THREE.CanvasTexture(canvas);
  texture.needsUpdate = true;
  return texture;
})();

function colorOf(node: GraphNode): string {
  if (node.kind === "core") return "#ffffff";
  if (node.kind === "keyword") return "#7ed7df";
  return node.type ? TYPE_META[node.type].color : "#9be7ff";
}

function baseOpacity(node: GraphNode): number {
  if (node.status === "archived") return 0.12;
  if (node.status === "superseded") return 0.1;
  if (node.status === "dormant") return 0.2;
  return node.kind === "keyword" ? 0.2 : 0.46;
}

function nodeSize(node: GraphNode): number {
  if (node.kind === "core") return 2.0;
  if (node.kind === "keyword") return 0.42 + Math.min(0.35, node.strength / 260);
  return 0.76 + Math.min(0.9, node.strength / 100);
}

function MemoryNode({
  node,
  position,
  activation,
  dimmed,
  selected,
  hovered,
  nodeScale,
  onSelect,
  onHover,
  showKeywords,
}: {
  node: GraphNode;
  position: [number, number, number];
  activation: number;
  dimmed: boolean;
  selected: boolean;
  hovered: boolean;
  nodeScale: number;
  onSelect: (id: string | null) => void;
  onHover: (id: string | null) => void;
  showKeywords: boolean;
}) {
  const spriteRef = useRef<THREE.Sprite>(null);
  const coreRef = useRef<THREE.Mesh>(null);
  const ringRef = useRef<THREE.Mesh>(null);
  const color = useMemo(() => new THREE.Color(colorOf(node)), [node]);
  const phase = useMemo(
    () => (node.id.split("").reduce((sum, char) => sum + char.charCodeAt(0), 0) % 997) / 157,
    [node.id],
  );
  const size = nodeSize(node) * (node.kind === "core" ? 1 : nodeScale);
  const opacity = baseOpacity(node) * (dimmed ? 0.28 : 1);
  const isKeyword = node.kind === "keyword";
  const visible = !isKeyword || showKeywords;

  useFrame(({ clock }) => {
    const t = clock.elapsedTime;
    const pulse = 0.5 + 0.5 * Math.sin(t * 0.9 + phase);
    const boosted = activation * 0.65 + (selected ? 0.25 : 0) + (hovered ? 0.12 : 0);
    if (spriteRef.current) {
      const material = spriteRef.current.material as THREE.SpriteMaterial;
      material.opacity = Math.min(1, opacity * (0.55 + pulse * 0.12 + boosted));
      const scale = size * (1.25 + activation * 0.55 + pulse * 0.04);
      spriteRef.current.scale.setScalar(scale);
    }
    if (coreRef.current) {
      coreRef.current.scale.setScalar(size * (0.24 + activation * 0.07));
    }
    if (ringRef.current) {
      const scale = size * (2.6 + activation * 1.3 + (selected ? 0.5 : 0));
      ringRef.current.scale.setScalar(scale);
      ringRef.current.rotation.z = t * 0.12;
    }
  });

  if (!visible) return null;

  return (
    <group position={position}>
      <sprite
        ref={spriteRef}
        onPointerOver={(event) => {
          event.stopPropagation();
          onHover(node.id);
          document.body.style.cursor = "pointer";
        }}
        onPointerOut={() => {
          onHover(null);
          document.body.style.cursor = "";
        }}
        onClick={(event) => {
          event.stopPropagation();
          onSelect(node.id);
        }}
      >
        <spriteMaterial
          map={GLOW_TEXTURE}
          color={color}
          transparent
          opacity={opacity}
          depthWrite={false}
          blending={THREE.AdditiveBlending}
        />
      </sprite>
      {node.kind !== "keyword" && (
        <mesh ref={coreRef}>
          <sphereGeometry args={[1, 12, 12]} />
          <meshBasicMaterial
            color={color}
            transparent
            opacity={(node.kind === "core" ? 0.95 : 0.82) * (dimmed ? 0.16 : 1)}
          />
        </mesh>
      )}
      {selected && (
        <mesh ref={ringRef}>
          <ringGeometry args={[0.72, 0.83, 48]} />
          <meshBasicMaterial
            color={color}
            transparent
            opacity={0.8}
            side={THREE.DoubleSide}
            blending={THREE.AdditiveBlending}
          />
        </mesh>
      )}
    </group>
  );
}

function GraphLinks({
  graph,
  layout,
  activation,
  showKeywords,
}: {
  graph: GraphData;
  layout: LayoutMap;
  activation: ActivationResult;
  showKeywords: boolean;
}) {
  const nodeById = useMemo(
    () => new Map(graph.nodes.map((node) => [node.id, node])),
    [graph.nodes],
  );
  const geometry = useMemo(() => {
    const positions: number[] = [];
    const colors: number[] = [];
    const base = new THREE.Color("#71aebe");
    const activeColor = new THREE.Color("#8ff6ff");
    const hasQuery = Boolean(activation.query.trim());
    for (const link of graph.links) {
      const source = nodeById.get(link.source);
      const target = nodeById.get(link.target);
      if (!source || !target) continue;
      const sourceKeyword = source.kind === "keyword";
      const targetKeyword = target.kind === "keyword";
      if (!showKeywords && (sourceKeyword || targetKeyword)) continue;
      const a = layout[link.source];
      const b = layout[link.target];
      if (!a || !b) continue;
      positions.push(...a, ...b);
      const sourceActivation = activation.scores[link.source] || 0;
      const targetActivation = activation.scores[link.target] || 0;
      const strength = Math.min(1, Math.max(sourceActivation, targetActivation));
      const c = base.clone().lerp(activeColor, strength * 0.95);
      if (link.kind === "relation") c.lerp(new THREE.Color("#ffd8a8"), 0.16);
      if (link.kind === "core") c.lerp(new THREE.Color("#8bb9c7"), 0.15);
      if (hasQuery && strength < 0.03) c.multiplyScalar(0.32);
      colors.push(c.r, c.g, c.b, c.r, c.g, c.b);
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute(
      "position",
      new THREE.Float32BufferAttribute(positions, 3),
    );
    geometry.setAttribute(
      "color",
      new THREE.Float32BufferAttribute(colors, 3),
    );
    return geometry;
  }, [graph.links, layout, activation, nodeById, showKeywords]);

  useEffect(() => () => geometry.dispose(), [geometry]);

  return (
    <lineSegments geometry={geometry}>
      <lineBasicMaterial
        vertexColors
        transparent
        opacity={0.5}
        depthWrite={false}
        blending={THREE.AdditiveBlending}
      />
    </lineSegments>
  );
}

function ActivationPaths({
  graph,
  layout,
  activation,
  showKeywords,
}: {
  graph: GraphData;
  layout: LayoutMap;
  activation: ActivationResult;
  showKeywords: boolean;
}) {
  const nodeById = useMemo(
    () => new Map(graph.nodes.map((node) => [node.id, node])),
    [graph.nodes],
  );
  const paths = activation.items
    .filter((item) => item.path.length > 1 && item.score > 0.12)
    .slice(0, 18);

  return (
    <>
      {paths.map((item) => {
        const points = item.path
          .map((id) => {
            const node = nodeById.get(id);
            if (!node) return null;
            if (!showKeywords && node.kind === "keyword") return null;
            return layout[id] || null;
          })
          .filter((point): point is [number, number, number] => Boolean(point));
        if (points.length < 2) return null;
        return (
          <Line
            key={item.id}
            points={points}
            color={item.direct ? "#9ff7ff" : "#ffd18a"}
            lineWidth={item.direct ? 1.8 : 1.2}
            transparent
            opacity={0.32 + item.score * 0.5}
            depthWrite={false}
          />
        );
      })}
    </>
  );
}

type LabelPoint = { id: string; x: number; y: number; visible: boolean };

function LabelProjector({
  graph,
  layout,
  selectedId,
  onProject,
}: {
  graph: GraphData;
  layout: LayoutMap;
  selectedId: string | null;
  onProject: (labels: LabelPoint[]) => void;
}) {
  const { camera, size } = useThree();
  const frame = useRef(0);
  const vector = useMemo(() => new THREE.Vector3(), []);
  const labels = useMemo(
    () => [
      ...graph.clusters.map((cluster) => ({
        id: `cluster:${cluster.id}`,
        position: [
          cluster.position[0] * 1.13,
          cluster.position[1] * 1.08 + 2,
          cluster.position[2] * 1.13,
        ] as [number, number, number],
      })),
      ...(selectedId && layout[selectedId]
        ? [{ id: "selected", position: [
            layout[selectedId][0],
            layout[selectedId][1] + 2.4,
            layout[selectedId][2],
          ] as [number, number, number] }]
        : []),
    ],
    [graph.clusters, layout, selectedId],
  );

  useFrame(() => {
    frame.current += 1;
    if (frame.current % 3 !== 0) return;
    const points: LabelPoint[] = [];
    for (const label of labels) {
      vector.set(...label.position).project(camera);
      const visible = vector.z < 1 && vector.x > -1.2 && vector.x < 1.2 && vector.y > -1.2 && vector.y < 1.2;
      points.push({
        id: label.id,
        x: (vector.x * 0.5 + 0.5) * size.width,
        y: (-vector.y * 0.5 + 0.5) * size.height,
        visible,
      });
    }
    onProject(points);
  });

  return null;
}

function CameraController({
  selectedId,
  layout,
  homeDistance,
}: {
  selectedId: string | null;
  layout: LayoutMap;
  homeDistance: number;
}) {
  const { camera, controls } = useThree();
  const controlsRef = useRef<OrbitControlsImpl | null>(null);
  const targetRef = useRef(new THREE.Vector3(0, 0, 0));
  const desiredRef = useRef<THREE.Vector3 | null>(null);

  useEffect(() => {
    controlsRef.current = controls as OrbitControlsImpl | null;
  }, [controls]);

  useEffect(() => {
    if (!selectedId) {
      desiredRef.current = new THREE.Vector3(0, 0, homeDistance);
      targetRef.current.set(0, 0, 0);
      return;
    }
    const position = layout[selectedId];
    if (!position) return;
    const target = new THREE.Vector3(...position);
    targetRef.current.copy(target);
    const distance = Math.max(26, target.length() * 0.9);
    const direction = target.length() > 0.1 ? target.clone().normalize() : new THREE.Vector3(0, 0, 1);
    desiredRef.current = target.clone().add(direction.multiplyScalar(distance)).add(new THREE.Vector3(0, 3, 0));
  }, [selectedId, layout, homeDistance]);

  useFrame(() => {
    const desired = desiredRef.current;
    if (!desired) return;
    camera.position.lerp(desired, 0.06);
    if (controlsRef.current) {
      controlsRef.current.target.lerp(targetRef.current, 0.08);
      controlsRef.current.update();
    }
    if (camera.position.distanceTo(desired) < 0.18) {
      desiredRef.current = null;
    }
  });

  return null;
}

function SceneContent(props: SceneProps) {
  const {
    graph,
    layout,
    activation,
    selectedId,
    focusId,
    hoveredId,
    activeTypes,
    showKeywords,
    onSelect,
    onHover,
    onLabelProject,
    homeDistance = 68,
  } = props;

  const visibleNodes = graph.nodes.filter((node) => {
    if (node.kind === "keyword") return showKeywords;
    if (node.kind === "core") return true;
    return node.type ? activeTypes.has(node.type) : false;
  });
  const nodeById = new Map(graph.nodes.map((node) => [node.id, node]));
  const hasQuery = Boolean(activation.query.trim());
  const visibleMemoryCount = visibleNodes.filter(
    (node) => node.kind === "memory",
  ).length;
  const nodeScale =
    visibleMemoryCount > 300
      ? 0.52
      : visibleMemoryCount > 120
        ? 0.68
        : visibleMemoryCount > 60
          ? 0.84
          : 1;

  return (
    <>
      <color attach="background" args={["#05070d"]} />
      <fog attach="fog" args={["#05070d", 42, 135]} />
      <ambientLight intensity={0.7} />
      <pointLight position={[0, 18, 18]} intensity={1.5} color="#9eefff" />
      <pointLight position={[-20, -12, -14]} intensity={0.7} color="#ff9bd1" />
      <Stars radius={95} depth={60} count={2400} factor={3.2} saturation={0} fade speed={0.15} />
      <GraphLinks
        graph={graph}
        layout={layout}
        activation={activation}
        showKeywords={showKeywords}
      />
      <ActivationPaths
        graph={graph}
        layout={layout}
        activation={activation}
        showKeywords={showKeywords}
      />
      <LabelProjector
        graph={graph}
        layout={layout}
        selectedId={selectedId}
        onProject={onLabelProject}
      />
      {visibleNodes.map((node) => {
        const position = layout[node.id];
        if (!position) return null;
        return (
          <MemoryNode
            key={node.id}
            node={node}
            position={position}
            activation={activation.scores[node.id] || 0}
            dimmed={
              hasQuery &&
              node.kind !== "core" &&
              (activation.scores[node.id] || 0) < 0.03
            }
            selected={selectedId === node.id}
            hovered={hoveredId === node.id}
            nodeScale={nodeScale}
            onSelect={onSelect}
            onHover={onHover}
            showKeywords={showKeywords}
          />
        );
      })}
      <OrbitControls
        makeDefault
        enableDamping
        dampingFactor={0.06}
        minDistance={8}
        maxDistance={140}
        autoRotate={false}
        onStart={() => {
          document.body.style.cursor = "grabbing";
        }}
        onEnd={() => {
          document.body.style.cursor = "";
        }}
      />
      <CameraController
        selectedId={focusId}
        layout={layout}
        homeDistance={homeDistance}
      />
      <EffectComposer multisampling={0}>
        <Bloom
          intensity={0.18}
          luminanceThreshold={0.4}
          luminanceSmoothing={0.65}
          mipmapBlur
        />
      </EffectComposer>
    </>
  );
}

export function MemoryGraph(props: SceneProps) {
  const memoryCount = props.graph.nodes.filter(
    (node) => node.kind === "memory",
  ).length;
  const homeDistance =
    memoryCount <= 10
      ? 34
      : memoryCount <= 30
        ? 48
        : memoryCount <= 120
          ? 60
          : 76;
  return (
    <Canvas
      dpr={[1, 2]}
      camera={{ position: [0, 0, homeDistance], fov: 50, near: 0.1, far: 240 }}
      gl={{ antialias: true, alpha: false, powerPreference: "high-performance" }}
      onCreated={({ gl }) => {
        gl.toneMapping = THREE.ACESFilmicToneMapping;
        gl.toneMappingExposure = 0.78;
      }}
      onPointerMissed={() => props.onSelect(null)}
    >
      <SceneContent {...props} homeDistance={homeDistance} />
    </Canvas>
  );
}
