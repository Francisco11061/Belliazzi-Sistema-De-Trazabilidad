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

    // Un campo se puede rellenar si está vacío, si conserva el valor con que se abrió la página
    // o si lo rellenó este mismo autocompletado. Lo que la persona escribió a mano no se toca.
    const alAbrir = new Map();
    for (const nombre of ['matricula_embarcacion', 'rpa_embarcacion', 'caleta_desembarque', 'codigo_agente']) {
        const entrada = campo(nombre);
        if (entrada) alAbrir.set(nombre, entrada.value);
    }
    const rellenados = new Map();

    function rellenar(valores) {
        for (const [nombre, valor] of Object.entries(valores)) {
            const entrada = campo(nombre);
            if (!entrada) continue;
            const libre = !entrada.value || entrada.value === alAbrir.get(nombre) || entrada.value === rellenados.get(nombre);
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
                entrada.value = alAbrir.get(nombre) || '';
            }
            rellenados.delete(nombre);
        }
    }

    function sugerencias({ entrada, lista, guardados, titulo, alElegir, alSoltar, aviso, texto, cierre = 'Revísalos antes de guardar.' }) {
        const porTitulo = new Map();
        for (const item of guardados) {
            const texto = titulo(item, guardados);
            porTitulo.set(normalizar(texto), item);
            lista.append(new Option(texto, texto));
        }
        let elegido = null;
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

    const camposBarco = ['matricula_embarcacion', 'rpa_embarcacion', 'caleta_desembarque', 'codigo_agente'];
    sugerencias({
        entrada: campo('nombre_embarcacion'),
        lista: bloque.querySelector('#embarcaciones-guardadas'),
        guardados: leer('datos-embarcaciones-guardadas'),
        // Si dos barcos se llaman igual, la matrícula y el RPA los distinguen en la lista.
        titulo: (barco, todos) => todos.filter(b => normalizar(b.nombre_embarcacion) === normalizar(barco.nombre_embarcacion)).length === 1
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

    function actualizarOrigen() {
        const esEmbarcacion = tipo.value === bloque.dataset.origenEmbarcacion;
        const esComercializadora = tipo.value === bloque.dataset.origenComercializadora;
        datos.hidden = datos.disabled = !esEmbarcacion;
        proveedor.hidden = proveedor.disabled = !esComercializadora;
    }
    tipo.addEventListener('change', actualizarOrigen);
    actualizarOrigen();
})();
