; Go symbols and edges

(function_declaration
  name: (identifier) @function.name) @function.def

(method_declaration
  name: (field_identifier) @method.name) @method.def

(type_declaration
  (type_spec
    name: (type_identifier) @type.name
    type: (struct_type))) @class.def

(type_declaration
  (type_spec
    name: (type_identifier) @interface.name
    type: (interface_type))) @interface.def

(type_declaration
  (type_spec
    name: (type_identifier) @type.name)) @type.def

(import_spec
  path: (interpreted_string_literal) @import.target) @import.stmt

(call_expression
  function: (identifier) @call.target) @call.expr

(call_expression
  function: (selector_expression
    field: (field_identifier) @call.target)) @call.expr
