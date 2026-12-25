@export()
@description('One workload with its own network.')
type spokeType = {
  name: string
  prefix: string
  vmSize: string
  @minValue(0)
  machines: int
  diskGb: int
}
