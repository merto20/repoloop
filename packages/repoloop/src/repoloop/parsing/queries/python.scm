; Python symbols and edges

(class_definition
  name: (identifier) @class.name) @class.def

(function_definition
  name: (identifier) @function.name) @function.def

(import_statement
  name: (dotted_name) @import.target) @import.stmt

(import_statement
  name: (aliased_import
    name: (dotted_name) @import.target)) @import.stmt

(import_from_statement
  module_name: (dotted_name) @import.target) @import.stmt

(import_from_statement
  module_name: (relative_import) @import.target) @import.stmt

(call
  function: (identifier) @call.target) @call.expr

(call
  function: (attribute
    attribute: (identifier) @call.target)) @call.expr
