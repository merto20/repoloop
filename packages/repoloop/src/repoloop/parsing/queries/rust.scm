; Rust symbols and edges

(struct_item
  name: (type_identifier) @class.name) @class.def

(enum_item
  name: (type_identifier) @type.name) @type.def

(trait_item
  name: (type_identifier) @interface.name) @interface.def

(type_item
  name: (type_identifier) @type.name) @type.def

(function_item
  name: (identifier) @function.name) @function.def

(const_item
  name: (identifier) @constant.name) @constant.def

(use_declaration
  argument: (_) @import.target) @import.stmt

(call_expression
  function: (identifier) @call.target) @call.expr

(call_expression
  function: (scoped_identifier
    name: (identifier) @call.target)) @call.expr

(call_expression
  function: (field_expression
    field: (field_identifier) @call.target)) @call.expr
