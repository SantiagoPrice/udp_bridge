#!/usr/bin/env python3
import os
import rclpy
from rclpy.node import Node
from std_msgs.msg import UInt8MultiArray
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.action import ActionClient
from nav2_msgs.action import NavigateToPose, DriveOnHeading
from builtin_interfaces.msg import Duration
from ament_index_python.packages import get_package_share_directory
from geometry_msgs.msg import PoseStamped

bt_path = os.path.join(get_package_share_directory('bts'), 'behavior_trees')


class TimerManagerNode(Node):
    def __init__(self):
        super().__init__('udp_nav_trigger_node')

        self.subscription = self.create_subscription(
            UInt8MultiArray,
            '/udp/raw',
            self.listener_callback,
            10
        )

        self.mic_subscription = self.create_subscription(
            UInt8MultiArray,
            '/ESP32/raw/mic',
            self.mic_callback,
            10
        )

        self.declare_parameter('isolated', False)
        self.declare_parameter('forward_speed', 0.1)       # m/s
        self.declare_parameter('max_distance', 2.0)        # m, safety cap
        self.declare_parameter('time_margin', 5.0)         # s added to expected time

        self.isolated = self.get_parameter('isolated').value

        self.command = ''
        self.distance = 0.0
        self.driving = False

        cb_group = ReentrantCallbackGroup()

        self.nav2_client = ActionClient(
            self, NavigateToPose, 'navigate_to_pose',
            callback_group=cb_group
        )

        self.drive_client = ActionClient(
            self, DriveOnHeading, 'drive_on_heading',
            callback_group=cb_group
        )

    # ---------- /udp/raw ----------
    def listener_callback(self, msg):
        if not msg.data:
            return

        self.command = bytes(msg.data).decode("utf-8", errors="ignore").strip()
        self.get_logger().info(f"Received data {self.command}")

        if "fridge" in self.command:
            g_msg = self.make_goal(0.18, 0.73, 0.691915, 0.721979)
        elif "TV" in self.command:
            g_msg = self.make_goal(1.5, 0.5, -0.7, 0.7)
        else:
            # Third case: command is a distance in meters, e.g. "0.5".
            # Only stored here; the drive starts when the mic topic arrives.
            try:
                self.distance = float(self.command)
            except ValueError:
                self.get_logger().warn(f"Unknown command: {self.command!r}")
                return
            self.get_logger().info(f"Distance set to {self.distance} m")
            return

        future = self.nav2_client.send_goal_async(g_msg)
        future.add_done_callback(self.goal_response_callback)

    # ---------- /ESP32/raw/mic ----------
    def mic_callback(self, msg):
        if not msg.data:
            return
        self.send_drive_on_heading()

    def make_goal(self, x, y, qz, qw):
        g_msg = NavigateToPose.Goal()
        g_msg.pose = PoseStamped()
        g_msg.pose.header.frame_id = 'map'
        g_msg.pose.header.stamp = self.get_clock().now().to_msg()
        g_msg.pose.pose.position.x = x
        g_msg.pose.pose.position.y = y
        g_msg.pose.pose.position.z = 0.0
        g_msg.pose.pose.orientation.x = 0.0
        g_msg.pose.pose.orientation.y = 0.0
        g_msg.pose.pose.orientation.z = qz
        g_msg.pose.pose.orientation.w = qw
        return g_msg

    def send_drive_on_heading(self):
        if self.driving:
            return  # a drive goal is already in progress

        max_dist = self.get_parameter('max_distance').value
        if self.distance <= 0.0 or self.distance > max_dist:
            self.get_logger().warn(
                f"Distance {self.distance} m out of range (0, {max_dist}]")
            return

        if not self.drive_client.server_is_ready():
            self.get_logger().warn('drive_on_heading server not available')
            return

        speed = float(self.get_parameter('forward_speed').value)
        margin = float(self.get_parameter('time_margin').value)
        allowance = self.distance / speed + margin

        goal = DriveOnHeading.Goal()
        goal.target.x = self.distance
        goal.target.y = 0.0
        goal.target.z = 0.0
        goal.speed = speed
        goal.time_allowance = Duration(
            sec=int(allowance),
            nanosec=int((allowance % 1) * 1e9)
        )

        self.get_logger().info(f"Driving forward {self.distance} m")
        self.driving = True
        self.distance = 0.0  # one-shot: needs a new distance from /udp/raw
        future = self.drive_client.send_goal_async(goal)
        future.add_done_callback(self.drive_response_callback)

    def drive_response_callback(self, future):
        goal_handle = future.result()
        if not goal_handle.accepted:
            self.get_logger().info('Drive goal rejected :(')
            self.driving = False
            return
        self.get_logger().info('Drive goal accepted :)')
        goal_handle.get_result_async().add_done_callback(self.drive_result_callback)

    def drive_result_callback(self, future):
        self.get_logger().info('Drive finished')
        self.driving = False

    def goal_response_callback(self, future):
        goal_handle = future.result()
        if not goal_handle.accepted:
            self.get_logger().info('Goal rejected :(')
            return
        self.get_logger().info('Goal accepted :)')


def main(args=None):
    rclpy.init(args=args)
    node = TimerManagerNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()