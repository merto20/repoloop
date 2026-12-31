; Java symbols and edges

(class_declaration
  name: (identifier) @class.name) @class.def

(interface_declaration
  name: (identifier) @interface.name) @interface.def

(enum_declaration
  name: (identifier) @type.name) @type.def

(method_declaration
  name: (identifier) @method.name) @method.def

(constructor_declaration
  name: (identifier) @method.name) @method.def

(import_declaration
  (scoped_identifier) @import.target) @import.stmt

(method_invocation
  name: (identifier) @call.target) @call.expr
