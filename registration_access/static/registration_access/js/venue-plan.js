/* Plan du lieu en 3D (three.js) : salle type, portes à leur place, public.
 *
 * const plan = FannPlan.create(element, { onSelect, onPlace });
 * plan.show({ title, inside, points });   affiche un événement
 * plan.select(id); plan.setPassage("entry" | "exit"); plan.walk(id, "in" | "out");
 */
(function () {
  const RADIUS = 12;
  const NIGHT = 0x0f2139;
  const NAVY = 0x1e3a5f;
  const TEAL = 0x3aa3ad;
  const AMBER = 0xe6a23c;
  const DOOR_HALF_ANGLE = 8;
  const DIRECTIONS = { entry: "Entrée", exit: "Sortie", both: "Entrée et sortie" };

  function webgl() {
    try {
      return Boolean(window.THREE && document.createElement("canvas").getContext("webgl2"));
    } catch (error) { return false; }
  }

  function radians(angle) { return angle * Math.PI / 180; }

  // 0° = nord (fond de la scène), sens des aiguilles d'une montre.
  function position(angle, radius, y) {
    return new THREE.Vector3(
      Math.sin(radians(angle)) * radius, y || 0, -Math.cos(radians(angle)) * radius
    );
  }

  function distance(first, second) {
    const gap = Math.abs(first - second) % 360;
    return Math.min(gap, 360 - gap);
  }

  // Suite de nombres stable : le décor ne bouge pas d'un affichage à l'autre.
  function randomizer(seed) {
    return function () {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
  }

  function material(color, options) {
    return new THREE.MeshStandardMaterial(Object.assign({ color: color, roughness: .75 }, options));
  }

  function screenTexture(text) {
    const canvas = document.createElement("canvas");
    canvas.width = 512;
    canvas.height = 288;
    const draw = canvas.getContext("2d");
    const paint = draw.createLinearGradient(0, 0, 512, 288);
    paint.addColorStop(0, "#1e3a5f");
    paint.addColorStop(1, "#2f7d86");
    draw.fillStyle = paint;
    draw.fillRect(0, 0, 512, 288);
    draw.fillStyle = "#e6a23c";
    draw.font = "600 30px Poppins, sans-serif";
    draw.textAlign = "center";
    draw.fillText("FannFlow", 256, 62);
    draw.fillStyle = "#fff";
    let size = 58;
    do {
      draw.font = "700 " + size + "px Poppins, sans-serif";
      size -= 4;
    } while (draw.measureText(text).width > 460 && size > 22);
    draw.fillText(text, 256, 172, 470);
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    return texture;
  }

  function create(element, options) {
    options = options || {};
    if (!webgl()) {
      element.classList.add("plan3d--off");
      const nothing = function () {};
      return { show: nothing, select: nothing, setPassage: nothing, walk: nothing, available: false };
    }
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.25;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFShadowMap;
    renderer.domElement.className = "plan3d__canvas";
    renderer.domElement.setAttribute("aria-hidden", "true");
    const labels = document.createElement("div");
    labels.className = "plan3d__labels";
    element.append(renderer.domElement, labels);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(40, 1, .1, 200);
    const home = new THREE.Vector3(0, 23, 33);
    camera.position.copy(home);
    const controls = new THREE.OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.enablePan = false;
    controls.enableZoom = false;
    controls.minPolarAngle = .35;
    controls.maxPolarAngle = 1.35;
    controls.autoRotate = !calm && options.rotate !== false;
    controls.autoRotateSpeed = .45;
    controls.addEventListener("start", function () {
      controls.autoRotate = false;
      flight = null;
    });

    scene.add(new THREE.HemisphereLight(0xbcd7ee, 0x1a2c45, 1.5));
    const moon = new THREE.DirectionalLight(0xffffff, 2);
    moon.position.set(-14, 26, 14);
    moon.castShadow = true;
    moon.shadow.mapSize.set(1024, 1024);
    Object.assign(moon.shadow.camera, { left: -24, right: 24, top: 24, bottom: -24, far: 70 });
    scene.add(moon);
    const glow = new THREE.PointLight(AMBER, 70, 18);
    glow.position.set(0, 5, 0);
    scene.add(glow);

    // ── Décor fixe ──────────────────────────────────────────────────────
    function add(geometry, paint, x, y, z, parent) {
      const mesh = new THREE.Mesh(geometry, paint);
      mesh.position.set(x || 0, y || 0, z || 0);
      mesh.castShadow = true;
      mesh.receiveShadow = true;
      (parent || scene).add(mesh);
      return mesh;
    }
    add(new THREE.CylinderGeometry(22, 22.6, .5, 96), material(0x18304c), 0, -.26, 0).castShadow = false;
    add(new THREE.CylinderGeometry(RADIUS + .5, RADIUS + .5, .12, 96), material(0x2a4a6d), 0, .04, 0).castShadow = false;
    // Gradins : un profil en escalier tourné autour de la scène.
    const steps = [[5.2, .1]];
    for (let index = 0; index < 5; index += 1) {
      const radius = 5.2 + index * .82;
      steps.push([radius, .32 + index * .36], [radius + .82, .32 + index * .36]);
    }
    steps.push([9.3, .1]);
    add(
      new THREE.LatheGeometry(steps.map(function (step) { return new THREE.Vector2(step[0], step[1]); }), 96),
      material(0x37597c, { side: THREE.DoubleSide, flatShading: true })
    );
    // Scène centrale, cadre et écran à quatre faces.
    add(new THREE.CylinderGeometry(2.9, 3.1, .6, 64), material(0x12243b), 0, .35, 0);
    const rim = add(new THREE.TorusGeometry(2.95, .07, 10, 80), new THREE.MeshBasicMaterial({ color: AMBER }), 0, .66, 0);
    rim.rotation.x = Math.PI / 2;
    const steel = material(0xa9bccd, { metalness: .5, roughness: .4 });
    [45, 135, 225, 315].forEach(function (angle) {
      const foot = position(angle, 2.7, 3.1);
      add(new THREE.CylinderGeometry(.07, .07, 5, 8), steel, foot.x, foot.y, foot.z);
      const spot = position(angle, 1.9, 3.1);
      const beam = add(
        new THREE.ConeGeometry(1.1, 5, 32, 1, true),
        new THREE.MeshBasicMaterial({
          color: angle % 180 === 45 ? AMBER : TEAL, transparent: true, opacity: .13,
          side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false,
        }), spot.x, spot.y, spot.z
      );
      beam.castShadow = false;
      beam.receiveShadow = false;
    });
    const truss = add(new THREE.TorusGeometry(2.7, .1, 8, 4), steel, 0, 5.6, 0);
    truss.rotation.set(Math.PI / 2, 0, 0);
    const screen = new THREE.Group();
    screen.position.y = 4.5;
    scene.add(screen);
    const screenPaint = new THREE.MeshBasicMaterial({ color: 0xffffff });
    [0, 90, 180, 270].forEach(function (angle) {
      const face = add(new THREE.PlaneGeometry(2.5, 1.4), screenPaint, 0, 0, 0, screen);
      face.position.copy(position(angle, 1.26));
      face.rotation.y = radians(180 - angle);
      face.castShadow = false;
    });
    add(new THREE.BoxGeometry(2.5, 1.44, 2.5), material(NIGHT), 0, 0, 0, screen);

    const people = { capacity: 260, mesh: null };
    (function buildSeats() {
      const random = randomizer(7);
      const helper = new THREE.Object3D();
      const spots = [];
      for (let row = 0; row < 5; row += 1) {
        const radius = 5.62 + row * .82;
        const seats = Math.floor(radius * 7.4);
        for (let seat = 0; seat < seats; seat += 1) {
          spots.push(position(seat * 360 / seats, radius, .34 + row * .36));
        }
      }
      const chairs = new THREE.InstancedMesh(new THREE.BoxGeometry(.34, .16, .3), material(0x6f8dab), spots.length);
      spots.forEach(function (spot, index) {
        helper.position.copy(spot);
        helper.position.y += .08;
        helper.lookAt(0, helper.position.y, 0);
        helper.updateMatrix();
        chairs.setMatrixAt(index, helper.matrix);
      });
      scene.add(chairs);
      for (let index = spots.length - 1; index > 0; index -= 1) {
        const other = Math.floor(random() * (index + 1));
        [spots[index], spots[other]] = [spots[other], spots[index]];
      }
      people.mesh = new THREE.InstancedMesh(new THREE.CapsuleGeometry(.13, .28, 4, 8), material(0xffffff), people.capacity);
      const colors = [0xe6a23c, 0x3aa3ad, 0xf3f6fa, 0xd96b5b, 0x8fb8de];
      for (let index = 0; index < people.capacity; index += 1) {
        helper.position.copy(spots[index]);
        helper.position.y += .42;
        helper.updateMatrix();
        people.mesh.setMatrixAt(index, helper.matrix);
        people.mesh.setColorAt(index, new THREE.Color(colors[Math.floor(random() * colors.length)]));
      }
      people.mesh.count = 0;
      people.mesh.castShadow = true;
      people.mesh.frustumCulled = false;
      scene.add(people.mesh);
    })();

    // ── Mur et portes : reconstruits quand une porte bouge ──────────────
    const building = new THREE.Group();
    scene.add(building);
    let points = [];
    let doors = new Map();
    let selected = null;
    let passage = "";
    let title = "";
    let flight = null;
    const walkers = [];

    function clear() {
      building.traverse(function (item) {
        if (item.geometry) item.geometry.dispose();
        if (item.material) item.material.dispose();
      });
      building.clear();
      doors = new Map();
      labels.replaceChildren();
    }

    function build() {
      clear();
      const helper = new THREE.Object3D();
      const panels = [];
      for (let angle = 0; angle < 360; angle += 3) {
        if (points.every(function (point) { return distance(point.angle, angle) > DOOR_HALF_ANGLE; })) panels.push(angle);
      }
      const wall = new THREE.InstancedMesh(new THREE.BoxGeometry(.6, 2, .26), material(0xd9e4ee), panels.length);
      const cap = new THREE.InstancedMesh(new THREE.BoxGeometry(.66, .14, .4), material(TEAL), panels.length);
      panels.forEach(function (angle, index) {
        helper.position.copy(position(angle, RADIUS, 1.05));
        helper.rotation.set(0, -radians(angle), 0);
        helper.updateMatrix();
        wall.setMatrixAt(index, helper.matrix);
        helper.position.y = 2.12;
        helper.updateMatrix();
        cap.setMatrixAt(index, helper.matrix);
      });
      wall.castShadow = cap.castShadow = wall.receiveShadow = true;
      building.add(wall, cap);

      const random = randomizer(23);
      for (let index = 0; index < 26; index += 1) {
        const angle = index * 360 / 26 + random() * 8;
        const radius = 16.5 + random() * 4;
        const height = 1.5 + random() * 1.3;
        if (points.some(function (point) { return distance(point.angle, angle) < 12; })) continue;
        const foot = position(angle, radius);
        add(new THREE.CylinderGeometry(.1, .14, .7, 6), material(0x6b5341), foot.x, .3, foot.z, building);
        add(new THREE.ConeGeometry(.75, height, 8), material(0x2f7d6b, { flatShading: true }), foot.x, .6 + height / 2, foot.z, building);
      }
      points.forEach(buildDoor);
      paint();
    }

    function buildDoor(point) {
      const group = new THREE.Group();
      group.position.copy(position(point.angle, RADIUS));
      group.rotation.y = -radians(point.angle);
      building.add(group);
      const frame = material(NAVY, { emissive: 0x000000 });
      add(new THREE.BoxGeometry(.5, 3.1, .8), frame, -1.45, 1.55, 0, group);
      add(new THREE.BoxGeometry(.5, 3.1, .8), frame, 1.45, 1.55, 0, group);
      add(new THREE.BoxGeometry(3.4, .55, .9), frame, 0, 3.2, 0, group);
      const light = add(new THREE.PlaneGeometry(2.4, 2.85), new THREE.MeshBasicMaterial({
        color: TEAL, transparent: true, opacity: .4, side: THREE.DoubleSide, depthWrite: false,
      }), 0, 1.5, 0, group);
      light.castShadow = false;
      const path = add(new THREE.PlaneGeometry(2.3, 8.6), material(0x3f6386), 0, .02, -4.9, group);
      path.rotation.x = -Math.PI / 2;
      path.castShadow = false;
      const arrows = [];
      const inward = point.direction !== "exit";
      const lanes = point.direction === "both" ? [[-.55, true], [.55, false]] : [[0, inward]];
      lanes.forEach(function (lane) {
        for (let index = 0; index < 3; index += 1) {
          const arrow = add(new THREE.CircleGeometry(.34, 3), new THREE.MeshBasicMaterial({
            color: lane[1] ? 0x7fd1a0 : 0xf0b75a, transparent: true, depthWrite: false,
          }), lane[0], .06, -2.6 - index * 1.5, group);
          arrow.rotation.set(-Math.PI / 2, 0, lane[1] ? -Math.PI / 2 : Math.PI / 2);
          arrow.castShadow = false;
          arrow.userData = { index: index, inward: lane[1] };
          arrows.push(arrow);
        }
      });
      const ring = add(new THREE.RingGeometry(1.9, 2.15, 48), new THREE.MeshBasicMaterial({
        color: AMBER, transparent: true, side: THREE.DoubleSide, depthWrite: false,
      }), 0, .09, 0, group);
      ring.rotation.x = -Math.PI / 2;
      ring.castShadow = false;

      const label = document.createElement(options.onSelect ? "button" : "span");
      if (options.onSelect) {
        label.type = "button";
        label.addEventListener("click", function () { choose(point.id); });
      }
      label.className = "plan3d__label plan3d__label--" + point.direction;
      const name = document.createElement("strong");
      name.textContent = point.name || "Nouvelle porte";
      const detail = document.createElement("small");
      label.append(name, detail);
      labels.append(label);
      doors.set(point.id, { point: point, group: group, frame: frame, light: light, ring: ring, arrows: arrows, label: label, detail: detail, flash: 0 });
      describe(doors.get(point.id));
    }

    function describe(door) {
      const count = options.counts && door.point.entered !== undefined
        ? " · " + door.point.entered + " ↘ " + door.point.left + " ↗" : "";
      door.detail.textContent = DIRECTIONS[door.point.direction] + count;
    }

    function usable(point) {
      return !passage || point.direction === "both" || point.direction === passage;
    }

    function paint() {
      doors.forEach(function (door, id) {
        const active = id === selected;
        const open = usable(door.point);
        door.ring.visible = active;
        door.light.material.color.set(active ? AMBER : TEAL);
        door.light.material.opacity = open ? (active ? .65 : .4) : .08;
        door.frame.color.set(active ? AMBER : (open ? 0x2c5684 : 0x31435a));
        door.arrows.forEach(function (arrow) { arrow.visible = open; });
        door.label.classList.toggle("is-active", active);
        door.label.classList.toggle("is-closed", !open);
        if (options.onSelect) {
          door.label.disabled = !open;
          door.label.setAttribute("aria-pressed", String(active));
        }
      });
    }

    function choose(id) {
      const door = doors.get(id);
      if (!door || !usable(door.point)) return;
      select(id);
      if (options.onSelect) options.onSelect(id);
    }

    function select(id) {
      selected = doors.has(id) ? id : null;
      paint();
      const door = doors.get(selected);
      controls.autoRotate = false;
      if (door && !options.onPlace) {
        // La caméra vient se placer devant la porte, un peu en hauteur.
        fly(position(door.point.angle, 33, 17));
      } else if (!door && !options.onPlace) {
        fly(home.clone());
      }
    }

    function fly(target) {
      if (calm) { camera.position.copy(target); return; }
      flight = { target: target };
    }

    function show(data) {
      points = data.points || [];
      if (data.title !== title) {
        title = data.title || "";
        if (screenPaint.map) screenPaint.map.dispose();
        screenPaint.map = screenTexture(title || "Votre événement");
        screenPaint.needsUpdate = true;
      }
      if (!points.some(function (point) { return point.id === selected; })) selected = null;
      build();
      crowd(data.inside || 0);
    }

    // Mise à jour en direct : chaque nouveau passage traverse sa porte.
    function update(data) {
      const same = data.points.length === points.length && data.points.every(function (point) {
        const door = doors.get(point.id);
        return door && door.point.angle === point.angle && door.point.name === point.name
          && door.point.direction === point.direction;
      });
      if (!same || data.title !== title) { show(data); return; }
      data.points.forEach(function (point) {
        const door = doors.get(point.id);
        for (let index = 0; index < Math.min(point.entered - door.point.entered, 5); index += 1) walk(point.id, "in", index * 450);
        for (let index = 0; index < Math.min(point.left - door.point.left, 5); index += 1) walk(point.id, "out", index * 450);
        Object.assign(door.point, point);
        describe(door);
      });
      crowd(data.inside || 0);
    }

    function crowd(count) { people.mesh.count = Math.min(count, people.capacity); }

    function walk(id, way, delay) {
      const door = doors.get(id);
      if (!door) return;
      const figure = new THREE.Group();
      const color = way === "in" ? 0x7fd1a0 : 0xf0b75a;
      add(new THREE.CapsuleGeometry(.34, .8, 4, 10), material(color, { emissive: color, emissiveIntensity: .35 }), 0, .8, 0, figure);
      add(new THREE.CylinderGeometry(.26, .26, .5, 14), material(0xf3dcc6), 0, 1.75, 0, figure);
      figure.visible = false;
      scene.add(figure);
      walkers.push({ figure: figure, door: door, way: way, start: performance.now() + (delay || 0) });
    }

    // ── Clic dans la scène : choisir ou placer une porte ────────────────
    const ray = new THREE.Raycaster();
    const floor = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
    let press = null;
    renderer.domElement.addEventListener("pointerdown", function (event) {
      press = { x: event.clientX, y: event.clientY };
    });
    renderer.domElement.addEventListener("pointerup", function (event) {
      if (!press || Math.hypot(event.clientX - press.x, event.clientY - press.y) > 6) return;
      const box = renderer.domElement.getBoundingClientRect();
      ray.setFromCamera(new THREE.Vector2(
        (event.clientX - box.left) / box.width * 2 - 1,
        1 - (event.clientY - box.top) / box.height * 2
      ), camera);
      const ground = ray.ray.intersectPlane(floor, new THREE.Vector3());
      if (!ground || ground.length() < 4) return;
      const angle = Math.round((Math.atan2(ground.x, -ground.z) * 180 / Math.PI + 360) % 360) % 360;
      if (options.onPlace) { options.onPlace(angle); return; }
      let nearest = null;
      doors.forEach(function (door, id) {
        const gap = distance(door.point.angle, angle);
        if (gap < 13 && (!nearest || gap < nearest.gap)) nearest = { id: id, gap: gap };
      });
      if (nearest && options.onSelect) choose(nearest.id);
    });

    // ── Boucle d'affichage, arrêtée quand le plan est caché ─────────────
    let visible = false;
    let running = false;
    let width = 0;
    let height = 0;
    const projected = new THREE.Vector3();

    function resize() {
      const box = element.getBoundingClientRect();
      if (!box.width || !box.height || (box.width === width && box.height === height)) return;
      width = box.width;
      height = box.height;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      // Sur un écran étroit, on élargit l'angle pour garder toute la salle.
      const base = options.base || 40;
      camera.fov = camera.aspect < 1.25 ? Math.min(base * 1.25 / camera.aspect, 72) : base;
      // Remonte la salle pour laisser la place aux boutons du bas.
      if (options.lift) camera.setViewOffset(width, height, 0, height * options.lift, width, height);
      camera.updateProjectionMatrix();
    }

    function frame(now) {
      if (!visible || document.hidden) { running = false; return; }
      window.requestAnimationFrame(frame);
      resize();
      if (flight) {
        // Rotation autour de la salle, sans jamais la traverser.
        const from = Math.atan2(camera.position.x, camera.position.z);
        const to = Math.atan2(flight.target.x, flight.target.z);
        const turn = Math.atan2(Math.sin(to - from), Math.cos(to - from));
        const angle = from + turn * .07;
        const flat = Math.hypot(camera.position.x, camera.position.z);
        const reach = flat + (Math.hypot(flight.target.x, flight.target.z) - flat) * .07;
        camera.position.set(Math.sin(angle) * reach, camera.position.y + (flight.target.y - camera.position.y) * .07, Math.cos(angle) * reach);
        if (camera.position.distanceTo(flight.target) < .1) flight = null;
      }
      controls.update();
      if (!calm) screen.rotation.y = now / 9000;
      const beat = calm ? 0 : now / 1000;
      doors.forEach(function (door, id) {
        if (id === selected) {
          door.ring.scale.setScalar(1 + Math.sin(beat * 3) * .07);
          door.ring.material.opacity = .75 + Math.sin(beat * 3) * .2;
        }
        door.arrows.forEach(function (arrow) {
          const order = arrow.userData.inward ? 2 - arrow.userData.index : arrow.userData.index;
          arrow.material.opacity = calm ? .7 : .25 + .65 * Math.max(0, Math.sin(beat * 3.2 - order * .9));
        });
        if (door.flash > now) door.light.material.opacity = .85;
        else if (door.flash) { door.flash = 0; paint(); }
        projected.copy(door.group.position);
        projected.y = 4.3;
        projected.project(camera);
        door.label.style.transform = "translate(-50%, -100%) translate("
          + ((projected.x + 1) / 2 * width).toFixed(1) + "px, "
          + ((1 - projected.y) / 2 * height).toFixed(1) + "px)";
        door.label.style.zIndex = String(id === selected ? 999 : Math.round((1 - projected.z) * 5000));
      });
      for (let index = walkers.length - 1; index >= 0; index -= 1) {
        const walker = walkers[index];
        const step = (now - walker.start) / 2600;
        if (step < 0) continue;
        if (step >= 1) {
          scene.remove(walker.figure);
          walker.figure.traverse(function (item) {
            if (item.geometry) { item.geometry.dispose(); item.material.dispose(); }
          });
          walkers.splice(index, 1);
          continue;
        }
        const radius = walker.way === "in" ? 20 - step * 10 : 10 + step * 10;
        walker.figure.visible = true;
        walker.figure.position.copy(position(walker.door.point.angle, radius, Math.abs(Math.sin(step * 26)) * .16));
        if (Math.abs(radius - RADIUS) < 1.6) walker.door.flash = now + 500;
      }
      renderer.render(scene, camera);
      labels.classList.add("is-ready");
    }

    function start() {
      if (running || !visible || document.hidden) return;
      running = true;
      window.requestAnimationFrame(frame);
    }
    new IntersectionObserver(function (entries) {
      visible = entries[entries.length - 1].isIntersecting;
      start();
    }).observe(element);
    document.addEventListener("visibilitychange", start);

    return {
      available: true,
      show: show,
      update: update,
      select: select,
      walk: walk,
      setPassage: function (value) { passage = value; paint(); },
    };
  }

  window.FannPlan = { create: create };
})();
