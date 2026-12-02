import { useState } from "react";
import { Link } from "react-router-dom";

import Alpaca from "../components/Alpaca";
import { Aviso } from "../components/ui";
import { api } from "../api/client";

export default function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [enviado, setEnviado] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const enviar = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      await api.post("/auth/forgot-password", { email });
      setEnviado(true);
    } catch (err: unknown) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      setError(
        status === 429
          ? "Demasiados intentos, espera un minuto."
          : "No pudimos enviar el enlace. Revisa tu conexión e inténtalo de nuevo.",
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="contenedor max-w-md py-16">
      <div className="text-center">
        <Alpaca className="mx-auto h-14 w-14 text-morado-texto" />
        <h1 className="mt-4 font-display text-3xl font-extrabold">Recuperar contraseña</h1>
        <p className="mt-2 text-tinta-suave">
          Escribe tu correo y te enviaremos un enlace para crear una nueva contraseña.
        </p>
      </div>

      <form className="panel mt-8 space-y-4 p-6" onSubmit={enviar}>
        {error && <Aviso tono="error">{error}</Aviso>}
        {enviado && (
          <Aviso tono="ok">
            Si el correo está registrado, te enviamos un enlace para restablecer la contraseña.
            Revisa también el spam.
          </Aviso>
        )}

        <div>
          <label htmlFor="email" className="etiqueta-campo">
            Correo electrónico
          </label>
          <input
            id="email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="campo"
            placeholder="tu@correo.cl"
          />
        </div>

        <button type="submit" disabled={loading} className="btn btn-primario w-full">
          {loading ? "Enviando…" : "Enviar enlace"}
        </button>
      </form>

      <p className="mt-6 text-center text-sm text-tinta-suave">
        ¿Te acordaste?{" "}
        <Link to="/login" className="enlace">
          Entra acá
        </Link>
      </p>
    </div>
  );
}
