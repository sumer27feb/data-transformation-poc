import type { JSONSchema, SchemaObject } from '../types/schema'

// Transient view descriptors only: never serialized or sent to the backend.
export interface FieldView {
  id: string
  name: string
  path: string
  parentPath: string | null
  pointer: (string | number)[]
  schema: JSONSchema
  required: boolean | null
  depth: number
  ancestors: string[]
  children: FieldView[]
}
const escapePointer = (s: string | number) => String(s).replace(/~/g, '~0').replace(/\//g, '~1')
export const pointerId = (parts: (string | number)[]) => '#' + parts.map(p => '/' + escapePointer(p)).join('')
const propertyPath = (path: string, name: string) => /^[A-Za-z_$][\w$]*$/.test(name) ? `${path}.${name}` : `${path}[${JSON.stringify(name)}]`
export function schemaTypes(schema: JSONSchema): string[] {
  if (typeof schema === 'boolean') return []
  return Array.isArray(schema.type) ? schema.type : typeof schema.type === 'string' ? [schema.type] : []
}
export function typeLabel(schema: JSONSchema): string {
  if (schema === true) return 'any'
  if (schema === false) return 'never'
  const types = schemaTypes(schema)
  if (types.length === 1 && types[0] === 'array') return `array<${schema.items === undefined ? 'unknown' : typeLabel(schema.items)}>`
  if (types.length) return types.join(' | ')
  if (schema.anyOf || schema.oneOf || schema.allOf) return 'combined'
  return 'unknown'
}
export function allowsNull(schema: JSONSchema): boolean | null {
  if (typeof schema === 'boolean') return schema
  const types = schemaTypes(schema)
  if (!types.length || schema.anyOf || schema.oneOf || schema.allOf || 'not' in schema || 'enum' in schema || 'const' in schema || '$ref' in schema) return null
  return types.includes('null')
}
export function buildTree(schema: JSONSchema): FieldView {
  function visit(value: JSONSchema, name: string, path: string, pointer: (string | number)[], ancestors: string[], parentPath: string | null, required: boolean | null): FieldView {
    const id = pointerId(pointer)
    const children: FieldView[] = []
    if (typeof value !== 'boolean') {
      const next = [...ancestors, id]
      for (const [key, child] of Object.entries(value.properties ?? {})) {
        children.push(visit(child, key, propertyPath(path, key), [...pointer, 'properties', key], next, path, (value.required ?? []).includes(key)))
      }
      if (value.items !== undefined) children.push(visit(value.items, '[item]', `${path}[*]`, [...pointer, 'items'], next, path, null))
      for (const keyword of ['anyOf', 'oneOf', 'allOf', 'prefixItems'] as const) {
        value[keyword]?.forEach((child, i) => children.push(visit(child, `${keyword} ${i + 1}`, keyword === 'prefixItems' ? `${path}[${i}]` : path, [...pointer, keyword, i], next, path, null)))
      }
    }
    return { id, name, path, pointer, ancestors, parentPath, required, depth: ancestors.length, schema: value, children }
  }
  return visit(schema, 'Root', '$', [], [], null, null)
}
export function flattenTree(root: FieldView): FieldView[] {
  return [root, ...root.children.flatMap(flattenTree)]
}
export function statistics(root: FieldView) {
  const nodes = flattenTree(root).slice(1)
  return {
    fields: typeof root.schema === 'boolean' ? 0 : Object.keys(root.schema.properties ?? {}).length,
    arrays: nodes.filter(n => schemaTypes(n.schema).includes('array')).length,
    objects: nodes.filter(n => schemaTypes(n.schema).includes('object')).length,
    primitives: nodes.filter(n => { const t = schemaTypes(n.schema); return t.length > 0 && t.every(v => !['object', 'array'].includes(v)) }).length,
  }
}
function at(root: unknown, pointer: (string | number)[]): unknown {
  return pointer.reduce<unknown>((v, k) => (v as Record<string | number, unknown>)[k], root)
}
export function updateField(root: JSONSchema, field: FieldView, patch: Partial<SchemaObject>, required?: boolean): JSONSchema {
  const clone = structuredClone(root)
  const target = at(clone, field.pointer)
  if (typeof target === 'object' && target !== null) Object.assign(target, patch)
  if (required !== undefined && field.required !== null) {
    const parent = at(clone, field.pointer.slice(0, -2)) as SchemaObject
    const names = new Set(parent.required ?? [])
    if (required) names.add(field.name); else names.delete(field.name)
    parent.required = [...names]
  }
  return clone
}

// These helpers edit the canonical JSON Schema, not the transient tree.
export const editableTypes = ['string', 'integer', 'number', 'boolean', 'object', 'array', 'null'] as const
export type EditableType = typeof editableTypes[number]
export function isProperty(field: FieldView) {
  return field.pointer.length >= 2 && field.pointer[field.pointer.length - 2] === 'properties'
}
export function isObjectContainer(field: FieldView) {
  return typeof field.schema !== 'boolean' && schemaTypes(field.schema).includes('object')
}
export function isArrayContainer(field: FieldView) {
  return typeof field.schema !== 'boolean' && schemaTypes(field.schema).includes('array')
}
export function makeSchema(type: EditableType, nullable = false, itemType: EditableType = 'string'): SchemaObject {
  const result: SchemaObject = { type: nullable && type !== 'null' ? [type, 'null'] : type }
  if (type === 'object') result.properties = {}
  if (type === 'array') result.items = itemType === 'array' ? {type:'array', items:{}} : makeSchema(itemType)
  return result
}
function own(obj: object, key: string) { return Object.prototype.hasOwnProperty.call(obj, key) }
function define(obj: Record<string, JSONSchema>, key: string, value: JSONSchema) {
  Object.defineProperty(obj, key, { value, writable: true, enumerable: true, configurable: true })
}
function objectAt(root: JSONSchema, pointer: (string | number)[]): SchemaObject {
  const value = at(root, pointer)
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Select an object schema first.')
  return value as SchemaObject
}
function checkName(properties: Record<string, JSONSchema>, name: string) {
  if (!name.trim()) throw new Error('A field name is required.')
  if (own(properties, name)) throw new Error('A field with that name already exists in this object.')
}
export function addProperty(root: JSONSchema, parent: FieldView, name: string, value: JSONSchema, required: boolean) {
  if (!isObjectContainer(parent)) throw new Error('New fields must belong to an object.')
  const next = structuredClone(root), target = objectAt(next, parent.pointer)
  const properties = target.properties ?? (target.properties = {})
  checkName(properties, name)
  define(properties, name, structuredClone(value))
  if (required) target.required = [...new Set([...(target.required ?? []), name])]
  return { schema: next, selected: pointerId([...parent.pointer, 'properties', name]) }
}
export function renameProperty(root: JSONSchema, field: FieldView, name: string, duplicate = false) {
  if (!isProperty(field)) throw new Error('Only object properties can be renamed or duplicated.')
  const parentPointer = field.pointer.slice(0, -2)
  if (name === field.name && !duplicate) return {schema: root, selected: field.id}
  const next = structuredClone(root), parent = objectAt(next, parentPointer)
  const properties = parent.properties ?? {}
  if (!own(properties, field.name)) throw new Error('Field no longer exists.')
  checkName(properties, name)
  if (duplicate) {
    define(properties, name, structuredClone(properties[field.name]))
    if (parent.required?.includes(field.name)) parent.required = [...parent.required, name]
  } else {
    // Keep the original property order and move its required constraint.
    const updated = Object.fromEntries(Object.entries(properties).map(([k,v]) => [k === field.name ? name : k, v]))
    parent.properties = updated
    if (parent.required) parent.required = parent.required.map(k => k === field.name ? name : k)
  }
  return {schema: next, selected: pointerId([...parentPointer, 'properties', name])}
}
export function removeProperty(root: JSONSchema, field: FieldView) {
  if (!isProperty(field)) throw new Error('Only object properties can be removed.')
  const parentPointer = field.pointer.slice(0, -2), next = structuredClone(root)
  const parent = objectAt(next, parentPointer)
  if (!parent.properties || !own(parent.properties, field.name)) throw new Error('Field no longer exists.')
  delete parent.properties[field.name]
  if (parent.required) parent.required = parent.required.filter(k => k !== field.name)
  return {schema: next, selected: pointerId(parentPointer)}
}
export function replaceFieldType(root: JSONSchema, field: FieldView, value: SchemaObject) {
  if (!field.pointer.length) throw new Error('The source record root remains an object.')
  const next = structuredClone(root)
  const previous = field.schema
  const replacement: SchemaObject = {...value}
  if (typeof previous !== 'boolean') {
    for (const k of ['description','title','$comment','deprecated','readOnly','writeOnly']) {
      if (own(previous,k)) replacement[k] = previous[k]
    }
  }
  const parent = at(next, field.pointer.slice(0,-1)) as Record<string | number, JSONSchema>
  Object.defineProperty(parent, field.pointer[field.pointer.length-1], {value:replacement, writable:true, enumerable:true, configurable:true})
  return {schema:next, selected:field.id}
}
export function defineArrayItems(root: JSONSchema, field: FieldView, value: SchemaObject) {
  if (!isArrayContainer(field)) throw new Error('Select an array first.')
  const next = structuredClone(root), target = objectAt(next, field.pointer)
  if (target.items !== undefined) throw new Error('Select the existing item schema to change its type.')
  target.items = value
  return {schema:next, selected:pointerId([...field.pointer,'items'])}
}
export type EditResult = {schema:JSONSchema; selected:string}
export type EditAction = 'add' | 'rename' | 'duplicate' | 'remove' | 'replaceType' | 'defineItems'
export interface EditRequest { action: EditAction; field: FieldView }
export function canReplaceType(field: FieldView) {
  return isProperty(field) || field.pointer[field.pointer.length - 1] === 'items'
}


// Replace only explicitly supported validation keywords, preserving schema structure.
export function replaceConstraints(root: JSONSchema, field: FieldView, keys: readonly string[], values: Record<string, unknown>): JSONSchema {
  const next = structuredClone(root)
  const target = objectAt(next, field.pointer)
  for (const key of keys) delete target[key]
  for (const key of keys) if (Object.hasOwn(values,key)) target[key] = values[key]
  return next
}
