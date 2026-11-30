import { describe, expect, it } from "vitest";

import { MENSAJE_WHATSAPP, normalizarNumero, urlWhatsApp } from "./whatsapp";

describe("normalizarNumero", () => {
  it("deja solo los dígitos de un número con formato", () => {
    expect(normalizarNumero("+56 9 1234 5678")).toBe("56912345678");
    expect(normalizarNumero("(+56) 9-1234-5678")).toBe("56912345678");
  });

  it("devuelve null si no hay número", () => {
    expect(normalizarNumero(undefined)).toBeNull();
    expect(normalizarNumero("")).toBeNull();
    expect(normalizarNumero("   ")).toBeNull();
  });

  it("devuelve null si no parece un teléfono", () => {
    expect(normalizarNumero("hola")).toBeNull();
    expect(normalizarNumero("1234567")).toBeNull(); // 7 dígitos: muy corto
    expect(normalizarNumero("1234567890123456")).toBeNull(); // 16 dígitos: muy largo
  });

  it("acepta los límites de 8 y 15 dígitos", () => {
    expect(normalizarNumero("12345678")).toBe("12345678");
    expect(normalizarNumero("123456789012345")).toBe("123456789012345");
  });
});

describe("urlWhatsApp", () => {
  it("arma la URL de wa.me con el mensaje codificado", () => {
    const url = urlWhatsApp("+56 9 1234 5678");
    expect(url).toBe(`https://wa.me/56912345678?text=${encodeURIComponent(MENSAJE_WHATSAPP)}`);
    expect(url).not.toContain(" "); // el mensaje no lleva espacios sin codificar
  });

  it("usa un mensaje propio si se pasa", () => {
    expect(urlWhatsApp("56912345678", "Quiero un tomo & más")).toBe(
      "https://wa.me/56912345678?text=Quiero%20un%20tomo%20%26%20m%C3%A1s",
    );
  });

  it("devuelve null si el número no es válido", () => {
    expect(urlWhatsApp(undefined)).toBeNull();
    expect(urlWhatsApp("abc")).toBeNull();
  });
});

describe("MENSAJE_WHATSAPP", () => {
  it("no lleva emojis: wa.me los convierte en «�»", () => {
    // Un emoji vive fuera del plano básico (> U+FFFF) y ocupa dos unidades UTF-16.
    const fueraDelPlanoBasico = [...MENSAJE_WHATSAPP].some((c) => (c.codePointAt(0) ?? 0) > 0xffff);
    expect(fueraDelPlanoBasico).toBe(false);
    expect(MENSAJE_WHATSAPP).not.toContain("�");
  });
});
