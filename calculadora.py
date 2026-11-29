def _validar_numeros(a: float, b: float) -> None:
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        raise TypeError("Los argumentos deben ser números")

def sumar(a: float, b: float) -> float:
    _validar_numeros(a, b)
    return a + b


def restar(a: float, b: float) -> float:
    _validar_numeros(a, b)
    return a - b


def multiplicar(a: float, b: float) -> float:
    _validar_numeros(a, b)
    return a * b


def dividir(a: float, b: float) -> float:
    _validar_numeros(a, b)
    if b == 0:
        raise ValueError("No se puede dividir entre cero")
    return a / b
