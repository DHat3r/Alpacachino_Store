import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import Alpaca from "../components/Alpaca";
import { Aviso } from "../components/ui";
import { api } from "../api/client";

export default function ResetPassword() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [confirmacion, setConfirmacion] = useState("");
  const [error, setError] = useState("");
  const [listo, setListo] = useState(false);
  const [loading, setLoading] = useState(false);

  const enviar = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (password !== confirmacion) {
      setError("Las contraseñas no coinciden.");
      return;
    }
    setLoading(true);
    try {
      await api.post("/auth/reset-password", { token, new_password: password });
      setListo(true);
    } catch (err: unknown) {
      const response = (
        err as { response?: { status?: number; data?: { detail?: unknown } } }
      )?.response;
      if (response?.status === 422) {
        setError("La contraseña necesita 8 caracteres, mayúscula, minúscula y número.");
      } else {
        const detail = response?.data?.detail;
        setError(
          typeof detail === "string"
            ? detail
            : "No pudimos restablecer la contraseña. Inténtalo de nuevo.",
        );
      }
    } finally {
      setLoading(false);
    }
  };

  if (!token) {
    return (
      <div className="contenedor max-w-md py-16">
        <div className="text-center">
          <Alpaca className="mx-auto h-14 w-14 text-morado-texto" />
          <h1 className="mt-4 font-display text-3xl font-extrabold">Restablecer contraseña</h1>
        </div>
        <div className="panel mt-8 space-y-4 p-6">
          <Aviso tono="error">
            Este enlace no tiene un token válido. Pide uno nuevo para restablecer tu contraseña.
          </Aviso>
          <Link to="/olvide-contrasena" className="btn btn-primario w-full">
            Pedir un nuevo enlace
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="contenedor max-w-md py-16">
      <div className="text-center">
        <Alpaca className="mx-auto h-14 w-14 text-morado-texto" />
        <h1 className="mt-4 font-display text-3xl font-extrabold">Restablecer contraseña</h1>
        <p className="mt-2 text-tinta-suave">Escribe tu nueva contraseña.</p>
      </div>

      <form className="panel mt-8 space-y-4 p-6" onSubmit={enviar}>
        {error && <Aviso tono="error">{error}</Aviso>}
        {listo && (
          <Aviso tono="ok">
            Tu contraseña fue actualizada.{" "}
            <Link to="/login" className="enlace">
              Entra con tu nueva contraseña
            </Link>
            .
          </Aviso>
        )}

        <div>
          <label htmlFor="password" className="etiqueta-campo">
            Nueva contraseña
          </label>
          <input
            id="password"
            type="password"
            autoComplete="new-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="campo"
          />
        </div>

        <div>
          <label htmlFor="confirmacion" className="etiqueta-campo">
            Repite la nueva contraseña
          </label>
          <input
            id="confirmacion"
            type="password"
            autoComplete="new-password"
            required
            value={confirmacion}
            onChange={(e) => setConfirmacion(e.target.value)}
            className="campo"
          />
        </div>

        <button type="submit" disabled={loading} className="btn btn-primario w-full">
          {loading ? "Guardando…" : "Guardar contraseña"}
        </button>
      </form>
    </div>
  );
}
