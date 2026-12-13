"""Provider-portable strict JSON Schema without losing local dictionary contracts.

Strict providers require closed object properties. Arbitrary signal/rail maps are
represented on the wire as [{key, value}], then restored before Pydantic checks.
Only shape is transformed; defaults and acceptance rules remain local.
"""
from copy import deepcopy


def _map_schema(node):
    return node.get('type') == 'object' and (isinstance(node.get('additionalProperties'), dict) or bool(node.get('patternProperties')))


def _map_value(node):
    return node.get('additionalProperties') if isinstance(node.get('additionalProperties'), dict) else next(iter(node['patternProperties'].values()))


def provider_schema(schema):
    def visit(node):
        if isinstance(node, list):
            return [visit(v) for v in node]
        if not isinstance(node, dict):
            return node
        if _map_schema(node):
            return {'type': 'array', 'description': 'Map entries. Keys must be unique; use an empty array for an empty map.', 'items': {'type':'object', 'properties': {'key': {'type':'string'}, 'value': visit(_map_value(node))}, 'required':['key','value'], 'additionalProperties':False}}
        result = {}
        # Constraints unsupported across providers are checked by strict Pydantic after decoding.
        omitted = {'default','title','discriminator','propertyNames','pattern','maxLength','minLength','minimum','maximum','exclusiveMinimum','exclusiveMaximum','minItems','maxItems'}
        for key, value in node.items():
            if key in omitted:
                continue
            if key == 'const':
                result['enum'] = [value]
            else:
                result['anyOf' if key == 'oneOf' else key] = visit(value)
        if result.get('type') == 'object':
            result['additionalProperties'] = False
            result['required'] = list(result.get('properties', {}))
        return result
    return visit(deepcopy(schema))


def decode_wire(value, schema):
    definitions = schema.get('$defs', {})
    def resolve(node):
        if '$ref' in node:
            ref = node['$ref']
            if not ref.startswith('#/$defs/'):
                raise ValueError('Unsupported schema reference')
            return definitions[ref.split('/')[-1]]
        return node
    def matches(value, node):
        node = resolve(node)
        if 'const' in node:
            return value == node['const']
        if 'anyOf' in node or 'oneOf' in node:
            return any(matches(value, n) for n in node.get('anyOf', node.get('oneOf')))
        kind = 'array' if _map_schema(node) else node.get('type')
        types = {'object':dict,'array':list,'string':str,'boolean':bool,'number':(int,float),'integer':int,'null':type(None)}
        if kind in types and not isinstance(value, types[kind]):
            return False
        if kind == 'object':
            return all(k not in value or matches(value[k], n) for k,n in node.get('properties', {}).items() if 'const' in n)
        return True
    def visit(value, node):
        node = resolve(node)
        if 'anyOf' in node or 'oneOf' in node:
            candidates = [n for n in node.get('anyOf',node.get('oneOf')) if matches(value,n)]
            if not candidates:
                raise ValueError('Structured response does not match its union contract')
            return visit(value,candidates[0])
        if _map_schema(node):
            if not isinstance(value,list):
                raise ValueError('Structured map must contain key/value entries')
            result = {}
            for item in value:
                if not isinstance(item,dict) or set(item) != {'key','value'} or not isinstance(item['key'],str) or item['key'] in result:
                    raise ValueError('Malformed or duplicate structured map key')
                result[item['key']] = visit(item['value'], _map_value(node))
            return result
        if node.get('type') == 'object' and isinstance(value,dict):
            return {k:visit(v,node.get('properties', {}).get(k,{})) for k,v in value.items()}
        if node.get('type') == 'array' and isinstance(value,list):
            return [visit(v,node.get('items',{})) for v in value]
        return value
    return visit(value,schema)
