/**
 * Junta classes ignorando valores falsos.
 *
 * Não usamos `tailwind-merge`: ele não resolve conflito entre as classes de token
 * próprias (`text-page-title`, `rounded-2`...) sem configuração extra, e uma dependência
 * a mais só para isso não compensa. A regra, então, é não deixar duas classes do mesmo
 * grupo na mesma lista: o componente expõe uma variante (prop) em vez de aceitar
 * `className` que sobrescreva padding, cor ou borda já definidos.
 */
export function cn(...classes: Array<string | false | null | undefined>): string {
  return classes.filter(Boolean).join(" ");
}
