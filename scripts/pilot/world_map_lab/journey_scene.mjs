import * as T from "three";
import { GLTFLoader } from "/detail/js/GLTFLoader.js";
import { configureTerrain } from "/detail/js/terrain-materials.mjs";

export async function createWorld(canvas, settings, model = "faggio") {
  if (!["faggio", "premier"].includes(model))
    throw Error("Неизвестный транспорт");
  const renderer = new T.WebGLRenderer({
    canvas,
    antialias: true,
    powerPreference: "high-performance",
  });
  const detailRadius = [320, 640, 960].includes(settings.detailRadius)
    ? settings.detailRadius : 320;
  const anisotropy = detailRadius > 320
    ? Math.min(16, renderer.capabilities.getMaxAnisotropy()) : 1;
  const scene = new T.Scene(),
    camera = new T.PerspectiveCamera(62, 1, 0.16, 5500);
  camera.up.set(0, 0, 1);
  scene.fog = new T.FogExp2(0xbbcfda, 0.00135);
  scene.background = new T.Color(0xb9d4e8);
  const sky = new T.Mesh(
    new T.SphereGeometry(4600, 32, 16),
    new T.ShaderMaterial({
      side: T.BackSide,
      depthWrite: false,
      uniforms: {},
      vertexShader:
        "varying vec3 v;void main(){v=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",
      fragmentShader:
        "varying vec3 v;void main(){vec3 n=normalize(v);float h=max(n.z,0.);vec3 c=mix(vec3(.79,.84,.86),vec3(.23,.52,.77),smoothstep(0.,.82,h));float s=clamp(dot(n,normalize(vec3(-.5,-.72,.43))),0.,1.);c+=vec3(.25,.19,.10)*pow(s,35.)+vec3(.8,.66,.43)*smoothstep(.9997,.99994,s);gl_FragColor=vec4(c,1.);}",
    }),
  );
  sky.frustumCulled = false;
  scene.add(sky);
  const light = new T.HemisphereLight(0xffffef, 0xb7a997, 2.0);
  light.up.set(0, 0, 1);
  light.position.z = 1;
  scene.add(light);
  const sun = new T.DirectionalLight(0xfff3da, 1.7);
  sun.position.set(-100, -150, 170);
  scene.add(sun);
  const get = async (url, type) => {
    const r = await fetch(url);
    if (!r.ok) throw Error("Недоступен ресурс " + url);
    return type === "json" ? r.json() : r.arrayBuffer();
  };
  async function loadModel(url) {
    let lastError;
    for (let attempt = 0; attempt < 3; attempt++) {
      const manager = new T.LoadingManager();
      let missing = null;
      let model;
      manager.onError = (resource) => {
        missing = resource;
      };
      try {
        const loader = new GLTFLoader(manager);
        if (attempt === 2) {
          // A valid PNG can still fail in the ImageBitmap decoder. The final
          // attempt uses the browser's image element and the same asset URL.
          loader.register((parser) => {
            parser.textureLoader = new T.TextureLoader(manager);
            parser.textureLoader.setCrossOrigin(parser.options.crossOrigin);
            parser.textureLoader.setRequestHeader(parser.options.requestHeader);
            return { name: "ArianeImageElement" };
          });
        }
        model = await loader.loadAsync(
          new URL(url, location.href).href,
        );
        if (!missing) {
          await configureTerrain(model, anisotropy, settings.terrainDetail !== "source");
          if (!missing) return model;
        }
        throw Error("Не загружена текстура " + missing);
      } catch (error) {
        if (model) disposeModel(model);
        lastError = error;
      }
    }
    throw lastError;
  }
  const [field, top, carAsset, profiles] = await Promise.all([
    get("/journey/horizon.bin"),
    new T.TextureLoader().loadAsync("/journey/terrain.jpg"),
    loadModel("/journey/" + model + ".glb"),
    get("/journey/vehicles.json", "json"),
  ]);
  const car = carAsset.scene;
  scene.add(car);
  const profile = profiles[model],
    bike = model === "faggio";
  const eyeHeight = bike ? profile.lift + profile.seat[2] + 0.61 : 1.23;
  const steerGroup = new T.Group();
  if (bike) {
    steerGroup.position.fromArray(profile.sockets.handlebars);
    car.add(steerGroup);
    car.updateMatrixWorld(true);
    for (const name of [
      "handlebars",
      "forks_front",
      "wheel_front",
      "mudguard",
    ]) {
      const part = car.getObjectByName(name);
      if (part) steerGroup.attach(part);
    }
  }

  top.colorSpace = T.SRGBColorSpace;
  const reloadDistance = 96;
  top.anisotropy = anisotropy;
  const terrain = settings.terrain,
    { bounds, cols, rows, nx, ny, stride } = terrain;
  const heights = new Int16Array(field),
    vertices = [],
    uv = [],
    indices = [];
  if (heights.length !== cols * rows)
    throw Error("Повреждена дальняя геометрия");
  for (let y = 0; y < rows; y++)
    for (let x = 0; x < cols; x++) {
      const i = y * cols + x,
        u = (x * stride + 0.5) / nx,
        v = (y * stride + 0.5) / ny;
      vertices.push(
        bounds.left + u * (bounds.right - bounds.left),
        bounds.top - v * (bounds.top - bounds.bottom),
        heights[i] / 8 - 1.3,
      );
      uv.push(u, 1 - v);
      if (
        x &&
        y &&
        [i, i - 1, i - cols, i - cols - 1].every((j) => heights[j] !== -32768)
      ) {
        indices.push(i - 1, i, i - cols - 1, i - cols - 1, i, i - cols);
      }
    }
  const g = new T.BufferGeometry();
  g.setAttribute("position", new T.Float32BufferAttribute(vertices, 3));
  g.setAttribute("uv", new T.Float32BufferAttribute(uv, 2));
  g.setIndex(indices);
  const distant = new T.MeshBasicMaterial({ map: top, side: T.DoubleSide });
  distant.onBeforeCompile = (s) => {
    s.vertexShader =
      "varying vec3 worldTerrain;\n" +
      s.vertexShader.replace(
        "#include <begin_vertex>",
        "#include <begin_vertex>\nworldTerrain=position;",
      );
    s.fragmentShader =
      "varying vec3 worldTerrain;\n" +
      s.fragmentShader.replace(
        "#include <map_fragment>",
        `if(distance(worldTerrain.xy,cameraPosition.xy)<${(detailRadius - reloadDistance - 19).toFixed(1)}) discard;\n#include <map_fragment>`,
      );
  };
  scene.add(new T.Mesh(g, distant));
  const cache = new Map();
  let group = new T.Group(),
    active = new Set(),
    anchor = null,
    pending = null,
    sectors = 0,
    sectorRetries = 0;
  scene.add(group);
  function disposeModel(a) {
    const geo = new Set(),
      mats = new Set(),
      tx = new Set();
    a.scene.traverse((m) => {
      if (m.isMesh) {
        geo.add(m.geometry);
        for (const mat of [].concat(m.material)) {
          mats.add(mat);
          if (mat.map) tx.add(mat.map);
          for (const texture of mat.arianeTerrainTextures ?? []) tx.add(texture);
        }
      }
    });
    geo.forEach((m) => m.dispose());
    mats.forEach((m) => m.dispose());
    tx.forEach((t) => {
      t.dispose();
      t.source.data?.close?.();
    });
  }
  async function asset(id) {
    if (!cache.has(id))
      cache.set(
        id,
        loadModel("/detail/model/" + id + ".glb").catch((e) => {
          cache.delete(id);
          throw e;
        }),
      );
    return cache.get(id);
  }
  function disposeInstances(layer) {
    layer.traverse((m) => {
      if (m.isInstancedMesh) m.dispose();
    });
  }
  async function retainAssets(ids) {
    for (const [id, promise] of cache) {
      if (ids.has(id)) continue;
      cache.delete(id);
      disposeModel(await promise);
    }
  }
  async function zone(x, y, z, parallelism) {
    const data = await get(
      "/api/neighborhood?" + new URLSearchParams({ x, y, z, radius: detailRadius }),
      "json",
    );
    const next = new T.Group(),
      keep = new Set(data.map((v) => v.id)),
      failures = [];
    let cursor = 0;
    async function worker() {
      while (cursor < data.length) {
        const e = data[cursor++];
        let a;
        try {
          a = await asset(e.id);
        } catch (error) {
          failures.push(`${e.id}: ${error?.message ?? error}`);
          continue;
        }
        a.scene.updateMatrixWorld(true);
        a.scene.traverse((mesh) => {
          if (!mesh.isMesh) return;
          if (!mesh.geometry.attributes.normal)
            mesh.geometry.computeVertexNormals();
          for (const material of [mesh.material].flat()) {
            if (material.map && material.map.anisotropy !== anisotropy) {
              material.map.anisotropy = anisotropy;
              material.map.needsUpdate = true;
            }
          }
          const inst = new T.InstancedMesh(
            mesh.geometry,
            mesh.material,
            e.instances.length,
          );
          const mat = new T.Matrix4(),
            pos = new T.Vector3(),
            q = new T.Quaternion(),
            scale = new T.Vector3(1, 1, 1);
          e.instances.forEach((t, i) => {
            pos.fromArray(t);
            q.fromArray(t, 3);
            mat.compose(pos, q, scale).multiply(mesh.matrixWorld);
            inst.setMatrixAt(i, mat);
          });
          inst.computeBoundingSphere();
          next.add(inst);
        });
      }
    }
    const done = await Promise.allSettled(
      Array.from({ length: Math.min(parallelism, data.length) }, worker),
    );

    for (const result of done)
      if (result.status === "rejected")
        failures.push(String(result.reason));
    if (failures.length) {
      disposeInstances(next);
      await retainAssets(active);
      const error = new Error(`Не загружены ресурсы сектора (${failures.length}). ${failures.slice(0, 4).join("; ")}`);
      error.name = "SectorResourceError";
      throw error;
    }
    scene.remove(group);
    disposeInstances(group);
    group = next;
    scene.add(group);
    active = keep;
    await retainAssets(active);
    anchor = [x, y, z];
    sectors++;
  }
  async function ensure(x, y, z) {
    if (
      anchor &&
      Math.hypot(x - anchor[0], y - anchor[1]) < reloadDistance &&
      Math.abs(z - anchor[2]) < 36
    )
      return;
    while (pending) await pending;
    if (
      !anchor ||
      Math.hypot(x - anchor[0], y - anchor[1]) >= reloadDistance ||
      Math.abs(z - anchor[2]) >= 36
    ) {
      pending = zone(x, y, z, 7).catch(async (error) => {
        if (error.name !== "SectorResourceError") throw error;
        sectorRetries++;
        await new Promise((resolve) => setTimeout(resolve, 200));
        return zone(x, y, z, 2);
      });
      try {
        await pending;
      } finally {
        pending = null;
      }
    }
  }
  function pose(pose) {
    const [x, y, z, a, p] = pose;
    camera.position.set(x, y, z);
    camera.lookAt(
      x + Math.cos(a) * Math.cos(p),
      y + Math.sin(a) * Math.cos(p),
      z + Math.sin(p),
    );
    sky.position.copy(camera.position);
    camera.updateMatrixWorld();
  }
  function size(width, height) {
    if (canvas.width === width && canvas.height === height) return;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }
  function vehicle(p, a, mounted, steer = 0, lean = 0) {
    car.visible = !!p && (!mounted || bike);
    if (!car.visible) return;
    const forward = mounted ? -profile.seat[1] : 0;
    const right = mounted ? 0 : profile.size[0] * 0.5 + 0.12;
    car.position.set(
      p[0] + Math.cos(a) * forward + Math.sin(a) * right,
      p[1] + Math.sin(a) * forward - Math.cos(a) * right,
      p[2] + profile.lift,
    );
    car.rotation.order = "ZYX";
    car.rotation.z = a - Math.PI / 2;
    car.rotation.y = mounted ? -lean : 0;
    steerGroup.rotation.z = mounted ? steer : 0;
  }
  function draw(p) {
    pose(p);
    renderer.setRenderTarget(null);
    renderer.render(scene, camera);
  }
  return {
    profile,
    eyeHeight,
    bike,
    ensure,
    pose,
    draw,
    size,
    vehicle,
    camera,
    scene,
    renderer,
    stats: () => ({ sectors, sectorRetries, models: cache.size, detailRadius, anisotropy }),
  };
}
