{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ custom_schema_name if custom_schema_name is not none else target.schema }}
{%- endmacro %}

{% test expression_is_true(model, expression, column_name=none) %}
    select * from {{ model }} where not ({{ expression }})
{% endtest %}

{% test unique_combination(model, columns) %}
    select {{ columns | join(', ') }}, count(*) from {{ model }}
    group by {{ columns | join(', ') }} having count(*) > 1
{% endtest %}

{% macro min_history_days() -%}
    {#- Earlier days a product needs before it is judged. Below 2 is refused: one earlier day is
        not a baseline, and 0 leaves the trailing median NULL so no row would ever be flagged. -#}
    {%- set days = var('min_history_days') | int -%}
    {%- if days < 2 -%}
        {{ exceptions.raise_compiler_error("min_history_days must be an integer >= 2, got " ~ var('min_history_days')) }}
    {%- endif -%}
    {{ days }}
{%- endmacro %}
