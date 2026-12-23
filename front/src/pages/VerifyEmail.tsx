import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { Aviso } from "../components/ui";
import { api } from "../api/client";
import { useAuth } from "../store/auth";

export default function VerifyEmail() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get("token") ?? "";
  const { user, setUser } = useAuth();
  const [estado, setEstado] = useState<"inicial" | "enviando" | "listo" | "error">("inicial");

  // Se confirma con un botón: algunos correos abren los enlaces solos para revisarlos.
  const confirmar = async () => {
    setEstado("enviando");
    try {
      await api.post("/auth/verify-email", { token });
      if (user) setUser({ ...user, is_verified: true });
      setEstado("listo");
    } catch {
      setEstado("error");
    }
  };

  return (
    <div className="contenedor max-w-md py-16">
      <h1 className="text-center font-display text-3xl font-extrabold">Verificar correo</h1>
      <div className="panel mt-8 space-y-4 p-6">
        {estado === "listo" ? (
          <Aviso tono="ok">
            Tu correo quedó verificado.{" "}
            <Link to="/catalogo" className="enlace">
              Ir al catálogo
            </Link>
            .
          </Aviso>
        ) : (
          <>
            {(estado === "error" || !token) && (
              <Aviso tono="error">
                El enlace no es válido o ya venció. Pide uno nuevo en Mi cuenta.
              </Aviso>
            )}
            <button
              type="button"
              onClick={confirmar}
              disabled={!token || estado === "enviando"}
              className="btn btn-primario w-full"
            >
              {estado === "enviando" ? "Confirmando…" : "Confirmar mi correo"}
            </button>
          </>
        )}
      </div>
    </div>
  );
}
