"""Quita del texto de una ficha los nombres de personas: el del asesor y las firmas.

El asesor firma muchas descripciones («Asesora Persona Inventada», «Persona Inventada | Century 21 …»).
Los teléfonos y correos se van con ``sin_contactos``; aquí se va el nombre, de dos maneras:

1. **El nombre conocido.** La respuesta de la ficha trae el nombre del asesor: se usa en memoria para
   borrarlo del texto, esté donde esté, y nunca se guarda (:class:`Persona`).
2. **La forma de una firma**, para nombres que la respuesta no dice y para las fichas ya guardadas:
   rol y nombre, nombre y marca (Century 21), «contactar a» y nombre, y un renglón que es solo un nombre
   junto a la firma o al contacto.

Lo que describe el inmueble se cuida: un nombre después de «calle», «edificio», «barrio»... es un lugar
(«Av. Persona Inventada») y queda, y una palabra de :data:`NO_ES_NOMBRE` nunca es parte de un nombre. Es
una regla, no una garantía: un nombre suelto en medio de una frase, que no sea el del asesor, no se ve.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass


def _norma(palabra: str) -> str:
    sin_tildes = unicodedata.normalize("NFD", palabra.casefold())
    return "".join(c for c in sin_tildes if not unicodedata.combining(c))


def _palabras(texto: str) -> frozenset[str]:
    return frozenset(texto.split())


#: Quién firma. Estos roles bastan solos.
ROLES = _palabras("agente agentes asesor asesora asesores asesoras broker brokers")
#: Estos también son otra cosa («corredor de ingreso», «mesa ejecutiva»): cuentan solo con su calificativo.
ROLES_CON_CALIFICATIVO = {
    **dict.fromkeys(("corredor", "corredora"), _palabras("inmobiliario inmobiliaria bienes propiedades inmuebles")),
    **dict.fromkeys(
        ("consultor", "consultora", "ejecutivo", "ejecutiva", "gestor", "gestora"),
        _palabras("inmobiliario inmobiliaria ventas comercial bienes"),
    ),
}
_TITULOS = _palabras("lic ing arq abog dr dra sr sra srta don dona")
#: Lo que puede ir entre el rol y el nombre.
_CALIFICATIVOS = (
    _palabras(
        "inmobiliario inmobiliaria inmobiliarios comercial de en ventas bienes raices propiedades inmuebles "
        "certificado certificada autorizado autorizada profesional senior junior independiente asociado asociada su "
        "tu mi nombre soy es"
    )
    | _TITULOS
)
_CONTACTO = _palabras(
    "contacto contactos contactar contactame contactate contactanos contactarse contactese contacta comunicarse "
    "comunicate comuniquese datos detalle detalles inf informacion informaciones informes info visita visitas "
    "consulta consultas whatsapp wsp cel celular telefono telf tel llamar llama llamame llame escribir escribe "
    "escribeme escribi escribime atte atentamente atiende soy"
)
#: Lo que puede ir entre la palabra de contacto y el nombre.
_ENLACES_CONTACTO = _palabras("a al con mi el la y o mas de para") | _CONTACTO | _TITULOS
_CONECTORES = _palabras("de del la las los")
_SEPARADORES = frozenset("|-–—,:/•·")

#: Después de estas palabras viene un lugar, no una persona.
LUGARES = _palabras(
    "calle calles c av avda avenidas avenida sobre pasaje pje plaza plazuela parque barrio b urbanizacion urb "
    "condominio cond edificio edif torre torres residencia residencial complejo colegio unidad escuela universidad "
    "clinica hospital iglesia parroquia templo mercado supermercado mall centro hotel club estadio puente rotonda "
    "canal zona san santa santo doctor general gral coronel cnl mariscal presidente esquina entre y e casi frente "
    "villa lomas jardines quinta"
)
#: Palabras que se escriben con mayúscula en los avisos y no son nombres de personas.
NO_ES_NOMBRE = (
    LUGARES
    | ROLES
    | frozenset(ROLES_CON_CALIFICATIVO)
    | _CALIFICATIVOS
    | _CONTACTO
    | _CONECTORES
    | _palabras(
        "a al con sin por para o u en que se lo le les un una uno dos tres cuatro cinco seis siete ocho nueve diez "
        "este esta estos estas nuestro nuestra mas muy todo toda todos todas solo ya no si hoy ahora aqui te "
        "century bs bob usd us sus m mt mts metros acceso accesos aire aires acondicionado acondicionados alquiler "
        "amoblado amoblada amplio amplia amplios amplias anticretico apartamento area areas ascensor ascensores "
        "agenda agende agendar bajo balcon balcones bano banos bar bauleras baulera bcb black calefon calidad cama "
        "caracteristicas casa chapa churrasquera churrasqueras cocina comedor comodo comoda completo completa comun "
        "comunes construccion construidos cowork credito deposito departamento departamentos dependencia digital "
        "directo directa disponibilidad disponible disponibles doble domiciliario dormitorio dormitorios ducha "
        "electrodomesticos encimera entrega equipada equipado equipados equipamiento equipetrol escritorio espacios "
        "estar estacionamiento estrategica estrenar estrena excelente exclusiva exclusivas exclusivo exterior "
        "familiar financiamiento garaje garajes gas gimnasio golf gran green gym home horno house hermoso hermosa "
        "iluminacion incluye infinita inmediata inmueble integrada integral inteligente inversion inversiones "
        "jacuzzi jardin juegos kitchenette lavanderia living loft lounge lujo luces master mejor modelo moderno "
        "moderna monoambiente natural negociable norte nuevo nueva oeste oficial oficina oficinas oportunidad out "
        "panoramica parqueo parqueos patio penthouse piscina piscinas piso pisos planta porcelanato portero precio "
        "precios premium preventa principal principales privada privado privilegiada promocion propiedad "
        "propiedades proyecto recepcion roof rooftop roperos sala salas salon sauna seguridad servicio servicios "
        "siguenos sky sofa social sociales spa sport studio suite suites superficie sur tecnologia terraza terreno "
        "top totalmente tower ubicacion ubicado ubicada urubo venta vende ventas ventanales vigilancia vista vistas "
        "visitanos vive vivir facebook instagram tiktok bolivia cochabamba paz cruz sierra tarija sucre oruro "
        "potosi beni pando lunes martes miercoles jueves viernes sabado domingo enero febrero marzo abril mayo "
        "junio julio agosto septiembre setiembre octubre noviembre diciembre"
    )
)

#: Nombres de pila comunes. Solo deciden donde la forma sola no alcanza (junto a una palabra de contacto).
NOMBRES_DE_PILA = _palabras(
    "abel adela adolfo adrian adriana aida alan alba alberto aldo alejandra alejandro alex alexander alexandra "
    "alfonso alfredo alicia alison alvaro amalia amanda amparo ana anabel anahi andrea andres andy angel angela "
    "angelica antonio ariana ariel armando arturo augusto barbara beatriz belen benjamin bernardo betty blanca "
    "brayan brenda brian bruno camila camilo carla carlos carmen carola carolina catalina cecilia celia cesar "
    "christian cinthia clara claudia claudio cristhian cristian cristina dalia daniel daniela dario david dayana "
    "debora denis denisse diana diego dora edgar edith edson eduardo edwin elena eliana elias elizabeth elsa elvira "
    "emilio emma enrique erica erick erika ernesto esteban estefania esther eugenia eva evelin evelyn fabian "
    "fabiana fabiola fabricio fatima federico felipe felix fernanda fernando flavia flavio francisco franco franz "
    "freddy gabriel gabriela galia genaro geraldine gerardo german gilda giovanna gisela gladys gloria gonzalo "
    "grace graciela grover guadalupe guido guillermo gustavo hector henry herlan herman hernan hilda horacio hugo "
    "humberto ignacio ines ingrid irene iris irma isaac isabel israel ivan ivana ivonne jackeline jacqueline jaime "
    "janeth javier jenny jesica jessica jesus jhon jhonny jimena joaquin joel jonathan jorge jose josue juan juana "
    "juanita judith julia julian juliana julieta julio karen karin karina karla katherine katia kevin laura lauren "
    "leandro leonardo leonor leslie leticia lidia lilian liliana limbert linda lizeth lola lorena lorenzo lourdes "
    "lucas lucero lucia luciana luis luisa luz mabel magali magaly maira manuel marcela marcelo marcia marco marcos "
    "margarita maria mariana mariano maribel mariel mariela marina mario marisol maritza marlene marta martha "
    "martin mary mateo matias maura mauricio maximo mayra melany melisa melissa mercedes micaela miguel milena "
    "milton miriam mirtha moises monica nadia nancy natalia nataly nelly nelson nestor nicolas nicole nilda noelia "
    "noemi nora norma octavio olga omar orlando oscar osvaldo pablo pamela paola patricia patricio paul paula "
    "paulina paulo pedro percy priscila rafael ramiro ramon raquel raul rebeca rene ricardo rita roberto rocio "
    "rodolfo rodrigo roger rolando romina ronald rosa rosario rosmery rossana roxana ruben ruth salome samuel "
    "sandra sandro santiago sara saul sebastian sergio shirley silvana silvia simon sofia soledad sonia stefany "
    "stephanie susana tamara tania tatiana teresa tomas valentina valeria vanesa vanessa vania veronica vicente "
    "victor victoria viviana vladimir walter wendy wilfredo william willy wilson ximena yamil yesica yolanda yovana "
    "zulma"
)

_TOKEN = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*|\d+|[^\w\s]|_")
_BORDES = " \t|,:/•·–—-"
#: Palabras de un nombre, como mucho («Persona Segunda Inventada Ficticia»).
_MAXIMO = 4


@dataclass(frozen=True)
class Persona:
    """El nombre del asesor tal como lo trae la respuesta. Vive solo en memoria."""

    pila: frozenset[str] = frozenset()
    apellidos: frozenset[str] = frozenset()

    @classmethod
    def de_textos(cls, pila: Iterable[str], apellidos: Iterable[str], completos: Iterable[str] = ()) -> Persona:
        """De los campos sueltos, y de un nombre completo: su primera palabra es de pila y el resto, apellidos."""

        def partir(texto: str) -> list[str]:
            return [p for p in map(_norma, re.findall(r"[^\W\d_]+", texto)) if len(p) >= 3 and p not in _CONECTORES]

        de_pila = {p for texto in pila for p in partir(texto)}
        de_apellido = {p for texto in apellidos for p in partir(texto)}
        for texto in completos:
            primera, *resto = partir(texto) or [""]
            if primera and primera not in de_apellido:
                de_pila.add(primera)
            de_apellido.update(resto)
        return cls(frozenset(de_pila), frozenset(de_apellido - de_pila))

    def __bool__(self) -> bool:
        return bool(self.pila or self.apellidos)


@dataclass(frozen=True)
class _Token:
    inicio: int
    fin: int
    norma: str
    #: Empieza con mayúscula: puede ser parte de un nombre.
    mayuscula: bool

    @property
    def palabra(self) -> bool:
        return self.norma[:1].isalpha()

    @property
    def nombrable(self) -> bool:
        return self.mayuscula and len(self.norma) >= 2 and self.norma not in NO_ES_NOMBRE


def _tokens(linea: str) -> list[_Token]:
    return [_Token(m.start(), m.end(), _norma(m[0]), m[0][0].isupper()) for m in _TOKEN.finditer(linea)]


def _es_marca(tokens: Sequence[_Token], i: int) -> int:
    """Cuántos tokens ocupa la marca que empieza en ``i`` («Century 21», «C21»); 0 si no es la marca."""
    if tokens[i].norma in ("century", "c") and i + 1 < len(tokens) and tokens[i + 1].norma == "21":
        # «C 21» separado es una calle; pegado es la marca.
        return 2 if tokens[i].norma == "century" or tokens[i].fin == tokens[i + 1].inicio else 0
    return 0


def _es_rol(tokens: Sequence[_Token], i: int) -> bool:
    norma = tokens[i].norma
    if norma in ROLES:
        return True
    calificativos = ROLES_CON_CALIFICATIVO.get(norma)
    siguientes = {t.norma for t in tokens[i + 1 : i + 3]}
    return calificativos is not None and bool(calificativos & siguientes)


def _hay_firma(tokens: Sequence[_Token]) -> bool:
    return any(_es_rol(tokens, i) or _es_marca(tokens, i) for i in range(len(tokens)))


def _hay_contacto(tokens: Sequence[_Token]) -> bool:
    return any(t.norma in _CONTACTO for t in tokens)


def _saltar_iniciales(tokens: Sequence[_Token], i: int) -> int:
    """Pasa las iniciales con punto («Persona S. Inventada») que haya desde ``i``."""
    while i + 1 < len(tokens) and tokens[i].mayuscula and len(tokens[i].norma) == 1 and tokens[i + 1].norma == ".":
        i += 2
    return i


def _nombre_desde(tokens: Sequence[_Token], i: int) -> int:
    """Hasta dónde (sin incluir) llega el nombre que empieza en ``i``; ``i`` si ahí no hay un nombre."""
    fin, palabras = i, 0
    while fin < len(tokens) and palabras < _MAXIMO:
        j = _saltar_iniciales(tokens, fin) if palabras else fin
        while palabras and j < len(tokens) and tokens[j].norma in _CONECTORES:
            j += 1
        if j >= len(tokens) or not tokens[j].nombrable:
            break
        fin, palabras = j + 1, palabras + 1
    return _saltar_iniciales(tokens, fin) if palabras else fin


def _termina(tokens: Sequence[_Token], i: int) -> bool:
    """Si en ``i`` el nombre ya se cerró: fin del renglón, puntuación, la marca o una palabra de contacto."""
    return i >= len(tokens) or not tokens[i].palabra or bool(_es_marca(tokens, i)) or tokens[i].norma in _CONTACTO


def _es_lugar(tokens: Sequence[_Token], i: int) -> bool:
    """Si lo que empieza en ``i`` viene después de «calle», «edificio», «San»..."""
    j = i - 1
    while j >= 0 and (tokens[j].norma in _CONECTORES or tokens[j].norma == "."):
        j -= 1
    return j >= 0 and tokens[j].norma in LUGARES


def _tramos_conocidos(tokens: Sequence[_Token], persona: Persona, *, habia_contacto: bool) -> list[tuple[int, int]]:
    """El nombre del asesor, en cualquier parte y sin mirar mayúsculas."""
    conocidas = persona.pila | persona.apellidos
    tramos = []
    i = 0
    while i < len(tokens):
        if tokens[i].norma not in conocidas:
            i += 1
            continue
        usadas, fin, j = {tokens[i].norma}, i + 1, i + 1
        while j < len(tokens):
            j = _saltar_iniciales(tokens, j)
            if j >= len(tokens):
                break
            if tokens[j].norma in conocidas:
                usadas.add(tokens[j].norma)
                fin = j + 1
            elif not (tokens[j].norma in _CONECTORES or (tokens[j].nombrable and j == fin)):
                break
            j += 1
        entero = bool(usadas & persona.pila) and bool(usadas & persona.apellidos)
        if entero:
            # Un segundo apellido que la respuesta no trae.
            while fin < len(tokens) and fin - i < _MAXIMO and tokens[fin].nombrable:
                fin += 1
            fin = _saltar_iniciales(tokens, fin)
        solo = i == 0 and fin == len(tokens)
        senalado = i > 0 and (tokens[i - 1].norma in _ENLACES_CONTACTO | _CALIFICATIVOS | ROLES | _SEPARADORES)
        senalado = senalado and (
            _hay_firma(tokens[:i]) or _hay_contacto(tokens[:i]) or any(t.norma == "nombre" for t in tokens[:i])
        )
        con_telefono = habia_contacto and _termina(tokens, fin)
        parcial = bool(usadas & persona.pila) and (solo or senalado or con_telefono)
        if (entero or parcial) and not _es_lugar(tokens, i):
            tramos.append((i, fin))
        i = fin
    return tramos


def _tramos_por_forma(tokens: Sequence[_Token], *, habia_contacto: bool) -> list[tuple[int, int]]:
    """Los nombres que delata la forma de la firma, dentro de un renglón."""
    en_mayusculas = all(t.mayuscula for t in tokens if t.palabra)
    tramos = []
    for i, token in enumerate(tokens):
        marca = _es_marca(tokens, i)
        rol = _es_rol(tokens, i)
        if rol:
            # «Asesora inmobiliaria: Persona Inventada».
            j = i + 1
            while j < len(tokens):
                salto = _es_marca(tokens, j)
                abreviatura = tokens[j].norma == "." and tokens[j - 1].norma in _TITULOS
                if not (salto or abreviatura or tokens[j].norma in _CALIFICATIVOS | _SEPARADORES):
                    break
                j += salto or 1
            fin = _nombre_desde(tokens, j)
            if fin > j and (
                _termina(tokens, fin) or (not en_mayusculas and (fin - j > 1 or tokens[j].norma in NOMBRES_DE_PILA))
            ):
                tramos.append((j, fin))
        if marca:
            # «Century 21 Persona Inventada»: solo con un nombre de pila; lo demás es la oficina.
            fin = _nombre_desde(tokens, i + marca)
            if fin - (i + marca) >= 2 and tokens[i + marca].norma in NOMBRES_DE_PILA:
                tramos.append((i + marca, fin))
        if rol or marca:
            # «Persona Inventada | Century 21 …», «Persona Inventada - Asesora».
            j = i
            while j > 0 and tokens[j - 1].norma in _CALIFICATIVOS | _SEPARADORES:
                j -= 1
            separado = any(t.norma in _SEPARADORES for t in tokens[j:i])
            inicio = j
            while inicio > 0 and (tokens[inicio - 1].nombrable or tokens[inicio - 1].norma in _CONECTORES):
                inicio -= 1
            empieza = inicio == 0 or tokens[inicio - 1].norma in _SEPARADORES | _TITULOS | {"."}
            largo = _nombre_desde(tokens, inicio) - inicio
            if separado and empieza and largo == j - inicio and largo >= 2:
                tramos.append((inicio, j))
        if token.norma in _CONTACTO:
            # «Informes con Persona Inventada».
            j = i + 1
            while j < len(tokens) and (tokens[j].norma in _ENLACES_CONTACTO | _SEPARADORES | {"."}):
                j += 1
            fin = _nombre_desde(tokens, j)
            if fin > j and _termina(tokens, fin):
                conocido = tokens[j].norma in NOMBRES_DE_PILA
                # Con un teléfono en el mismo renglón, dos palabras con mayúscula ya son quien atiende.
                if conocido or (habia_contacto and fin - j >= 2 and not en_mayusculas):
                    tramos.append((j, fin))
    return [t for t in tramos if not _es_lugar(tokens, t[0])]


def _solo_un_nombre(tokens: Sequence[_Token]) -> bool:
    palabras = [t for t in tokens if t.norma not in _SEPARADORES | _TITULOS | {"."}]
    return 2 <= len(palabras) <= _MAXIMO + 1 and _nombre_desde(palabras, 0) == len(palabras)


def _es_resto_de_firma(tokens: Sequence[_Token]) -> bool:
    """Si, quitado el nombre, solo queda el rol, la marca con su oficina o la palabra de contacto."""
    i = 0
    while i < len(tokens):
        marca = _es_marca(tokens, i)
        if marca:
            i += marca
            tope = i + 3
            while i < min(len(tokens), tope) and tokens[i].palabra and tokens[i].mayuscula:
                i += 1
            continue
        token = tokens[i]
        if token.palabra and token.norma not in ROLES | _CALIFICATIVOS | _ENLACES_CONTACTO:
            if token.norma not in ROLES_CON_CALIFICATIVO:
                return False
        elif not token.palabra and token.norma.isdigit():
            return False
        i += 1
    return True


def quitar_nombres(
    lineas: Sequence[str], persona: Persona | None = None, habia_contacto: Sequence[bool] | None = None
) -> list[str]:
    """Los renglones sin el nombre del asesor ni las firmas; un renglón que era solo la firma queda vacío.

    ``habia_contacto`` dice en qué renglones se acaba de borrar un teléfono, un correo o un enlace: ahí, lo
    que queda suelto es el nombre de quien atiende.
    """
    marcas = list(habia_contacto) if habia_contacto is not None else [False] * len(lineas)
    por_linea = [_tokens(linea) for linea in lineas]
    firmas = [_hay_firma(t) for t in por_linea]
    contactos = [_hay_contacto(t) or m for t, m in zip(por_linea, marcas, strict=True)]
    salida = []
    for n, (linea, tokens) in enumerate(zip(lineas, por_linea, strict=True)):
        vecinos = [k for k in (n - 1, n + 1) if 0 <= k < len(lineas)]
        if _solo_un_nombre(tokens):
            de_pila = next(t.norma for t in tokens if t.nombrable) in NOMBRES_DE_PILA
            junto_a_firma = any(firmas[k] for k in vecinos)
            junto_a_contacto = any(contactos[k] for k in vecinos)
            if marcas[n] or junto_a_firma or (junto_a_contacto and de_pila):
                salida.append("")
                continue
        tramos = _tramos_por_forma(tokens, habia_contacto=marcas[n])
        if persona:
            tramos += _tramos_conocidos(tokens, persona, habia_contacto=marcas[n])
        if not tramos:
            salida.append(linea)
            continue
        fuera = {i for inicio, fin in tramos for i in range(inicio, fin)}
        if _es_resto_de_firma([t for i, t in enumerate(tokens) if i not in fuera]):
            salida.append("")
            continue
        letras = list(linea)
        for inicio, fin in tramos:
            for k in range(tokens[inicio].inicio, tokens[fin - 1].fin):
                letras[k] = " "
        salida.append(" ".join("".join(letras).split()).strip(_BORDES))
    return salida
