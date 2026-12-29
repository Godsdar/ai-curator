/** What a person has changed in a form, compared with the last answer of the server. Only that is
 *  sent: the page may have been open for a day, and the old values of the other fields would undo
 *  the work of a colleague. For one field that both have changed the last one wins. */
export function changed<T extends object>(values: T, loaded: T): Partial<T> {
  const isNew = ([name, value]: [string, unknown]) => JSON.stringify(value) !== JSON.stringify(loaded[name as keyof T]);
  return Object.fromEntries(Object.entries(values).filter(isNew)) as Partial<T>;
}
