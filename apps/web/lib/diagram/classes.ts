/** The attribute that picks a resource's size or class, per type. The catalog lists its options. */
export const CLASS_ATTRIBUTES: Record<string, string> = {
  aws_instance: "instance_type",
  aws_db_instance: "instance_class",
};
