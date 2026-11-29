(() => {
    const bloque = document.querySelector('[data-origen-embarcacion]');
    if (!bloque) return;

    const tipo = bloque.querySelector('[name="tipo_origen"]');
    const datos = bloque.querySelector('[data-datos-embarcacion]');
    const proveedor = bloque.querySelector('[data-datos-proveedor]');
    const campo = nombre => bloque.querySelector(`[name="${nombre}"]`);
    const normalizar = valor => valor.trim().toLocaleLowerCase('es-CL');
    const leer = id => JSON.parse(bloque.querySelector(`#${id}`).textContent);
    const fechaCorta = iso => iso.split('-').reverse().slice(0, 2).join('/');

    // Solo reemplazar datos vacíos o vinculados al origen anterior.
    const rellenados = new Map();
    const camposBarco = ['matricula_embarcacion', 'rpa_embarcacion', 'caleta_desembarque', 'codigo_agente'];
    for (const nombre of camposBarco) {
        campo(nombre).addEventListener('input', () => rellenados.delete(nombre));
    }

    function rellenar(valores) {
        for (const [nombre, valor] of Object.entries(valores)) {
            const entrada = campo(nombre);
            if (!entrada) continue;
            const libre = !entrada.value || entrada.value === rellenados.get(nombre);
            if (libre) {
                entrada.value = valor;
                rellenados.set(nombre, valor);
            }
        }
    }

    function deshacer(nombres) {
        for (const nombre of nombres) {
            const entrada = campo(nombre);
            if (entrada && rellenados.has(nombre) && entrada.value === rellenados.get(nombre)) {
                entrada.value = '';
            }
            rellenados.delete(nombre);
        }
    }

    function sugerencias({ entrada, lista, guardados, titulo, alElegir, alSoltar, aviso, texto, cierre = 'Revísalos antes de guardar.' }) {
        const porTitulo = new Map();
        for (const item of guardados) {
            const texto = titulo(item);
            porTitulo.set(normalizar(texto), item);
            lista.append(new Option(texto, texto));
        }
        // En la pantalla de corrección, identificar también el origen cargado desde la base.
        let elegido = entrada.value.trim() ? entrada.value : null;
        entrada.addEventListener('input', () => {
            const item = porTitulo.get(normalizar(entrada.value));
            if (item) {
                if (elegido && elegido !== item) alSoltar();
                alElegir(item);
                aviso.textContent = `${texto} (${fechaCorta(item.fecha)}). ${cierre}`;
            } else if (elegido) {
                alSoltar();
                aviso.textContent = '';
            }
            elegido = item || null;
        });
    }

    const barcos = leer('datos-embarcaciones-guardadas');
    const nombresBarco = new Map();
    for (const barco of barcos) {
        const nombre = normalizar(barco.nombre_embarcacion);
        nombresBarco.set(nombre, (nombresBarco.get(nombre) || 0) + 1);
    }
    const embarcacionInicial = tipo.value === bloque.dataset.origenEmbarcacion && campo('nombre_embarcacion').value;
    const proveedorInicial = tipo.value === bloque.dataset.origenComercializadora && campo('proveedor').value;
    const camposIniciales = embarcacionInicial ? camposBarco : proveedorInicial ? ['codigo_agente'] : [];
    for (const nombre of camposIniciales) rellenados.set(nombre, campo(nombre).value);

    sugerencias({
        entrada: campo('nombre_embarcacion'),
        lista: bloque.querySelector('#embarcaciones-guardadas'),
        guardados: barcos,
        // Si dos barcos se llaman igual, la matrícula y el RPA los distinguen en la lista.
        titulo: barco => nombresBarco.get(normalizar(barco.nombre_embarcacion)) === 1
            ? barco.nombre_embarcacion
            : [barco.nombre_embarcacion, barco.matricula_embarcacion, barco.rpa_embarcacion].filter(Boolean).join(' — '),
        alElegir: barco => {
            campo('nombre_embarcacion').value = barco.nombre_embarcacion;
            rellenar(Object.fromEntries(camposBarco.map(nombre => [nombre, barco[nombre]])));
        },
        alSoltar: () => deshacer(camposBarco),
        aviso: bloque.querySelector('[data-aviso-embarcacion]'),
        texto: 'Datos de la última vez que llegó este barco',
    });

    sugerencias({
        entrada: campo('proveedor'),
        lista: bloque.querySelector('#proveedores-guardados'),
        guardados: leer('datos-proveedores-guardados'),
        titulo: item => item.proveedor,
        alElegir: item => {
            campo('proveedor').value = item.proveedor;
            rellenar({ codigo_agente: item.codigo_agente });
        },
        alSoltar: () => deshacer(['codigo_agente']),
        aviso: bloque.querySelector('[data-aviso-proveedor]'),
        texto: 'Código de agente de la última recepción de este proveedor',
        cierre: 'Revísalo antes de guardar.',
    });

    // El código pertenece al origen elegido. Cada tipo conserva su propio borrador.
    const agente = campo('codigo_agente');
    const agentes = new Map();
    let tipoAnterior = tipo.value;

    function actualizarOrigen() {
        if (tipoAnterior !== tipo.value) {
            agentes.set(tipoAnterior, { valor: agente.value,
                sugerido: rellenados.get('codigo_agente') });
            const anterior = agentes.get(tipo.value);
            agente.value = anterior?.valor || '';
            rellenados.delete('codigo_agente');
            if (anterior?.sugerido !== undefined) rellenados.set('codigo_agente', anterior.sugerido);
            tipoAnterior = tipo.value;
        }
        const esEmbarcacion = tipo.value === bloque.dataset.origenEmbarcacion;
        const esComercializadora = tipo.value === bloque.dataset.origenComercializadora;
        datos.hidden = datos.disabled = !esEmbarcacion;
        proveedor.hidden = proveedor.disabled = !esComercializadora;
    }
    tipo.addEventListener('change', actualizarOrigen);
    actualizarOrigen();
})();
