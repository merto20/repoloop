; TypeScript / TSX symbols and edges

(class_declaration
  name: (type_identifier) @class.name) @class.def

(interface_declaration
  name: (type_identifier) @interface.name) @interface.def

(type_alias_declaration
  name: (type_identifier) @type.name) @type.def

(function_declaration
  name: (identifier) @function.name) @function.def

(method_definition
  name: (property_identifier) @method.name) @method.def

(lexical_declaration
  (variable_declarator
    name: (identifier) @function.name
    value: (arrow_function))) @function.def

(import_statement
  source: (string) @import.target) @import.stmt

(export_statement
  source: (string) @export.target) @export.stmt

(call_expression
  function: (identifier) @call.target) @call.expr

(call_expression
  function: (member_expression
    property: (property_identifier) @call.target)) @call.expr
