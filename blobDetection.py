import cv2
import numpy as np
import requests
import time
import threading
from collections import deque
from tkinter import Tk, Toplevel, Label, LabelFrame, Scale, Button, DoubleVar, HORIZONTAL
from PIL import Image, ImageTk

class ThreadedCamera:
    """Thread-based camera capture for minimal latency"""
    def __init__(self, src):
        self.src = src
        self.cap = cv2.VideoCapture(src)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        
        # Use deque with maxlen=1 to always keep only the latest frame
        self.frame_queue = deque(maxlen=1)
        self.stopped = False
        self.lock = threading.Lock()
        
        # Start capture thread
        self.thread = threading.Thread(target=self._update, daemon=True)
        self.thread.start()
        
    def _update(self):
        """Continuously grab frames in background thread"""
        while not self.stopped:
            if self.cap.isOpened():
                # Grab and decode in one step
                ret, frame = self.cap.read()
                if ret:
                    # Replace old frame with new one (deque maxlen=1 does this automatically)
                    with self.lock:
                        if len(self.frame_queue) > 0:
                            self.frame_queue.clear()
                        self.frame_queue.append(frame)
            time.sleep(0.001)  # Very short sleep to prevent CPU spinning
    
    def read(self):
        """Get the most recent frame"""
        with self.lock:
            if len(self.frame_queue) > 0:
                return True, self.frame_queue[0]
            return False, None
    
    def release(self):
        """Stop the thread and release camera"""
        self.stopped = True
        self.thread.join(timeout=1.0)
        self.cap.release()
    
    def isOpened(self):
        """Check if camera is opened"""
        return self.cap.isOpened()

class AutonomousBlobTracker:
    def __init__(self, esp32_ip="192.168.4.1", root=None):
        # ESP32 connection
        self.esp32_ip = esp32_ip
        self.esp32_url = f"http://{esp32_ip}/control"
        
        # Default HSV color range (Blue)
        self.lower_hsv = np.array([34, 64, 143])
        self.upper_hsv = np.array([66, 146, 255])

        # Blob size limits (in pixels)
        self.min_blob_area = 300
        self.max_blob_area = 50000
        
        # Tracking state
        self.last_position = None
        self.frames_lost = 0
        self.max_frames_lost = 10
        
        # Control parameters
        self.dead_zone = 30  # Pixels from center where no movement needed
        self.base_speed = 254  # Base motor speed (increased for faster response)
        self.max_speed = 255  # Maximum motor speed
        self.min_motor_speed = 254  # Minimum motor speed
        
        # Movement timing
        self.last_command_time = 0
        self.command_interval = 0.05  # Send commands every 50ms for faster response
        
        # Tkinter root window (hidden)
        self.root = root
        
        # HSV Finder window reference
        self.hsv_finder_window = None
        
        # ESP32 connection status
        self.esp32_connected = False
        self.last_esp32_check = 0
        self.esp32_check_interval = 5.0  # Check every 5 seconds
        
        # ESP32 connection test
        self.test_connection()
        
    def test_connection(self):
        """Test connection to ESP32 (non-blocking)"""
        def _test():
            try:
                response = requests.get(f"http://{self.esp32_ip}/", timeout=1)
                if response.status_code == 200:
                    self.esp32_connected = True
                    print("✓ Connected to ESP32 successfully!")
                    return True
            except:
                self.esp32_connected = False
                print("✗ Warning: Could not connect to ESP32")
                print(f"  ESP32 IP: {self.esp32_ip}")
                print("  Video will work fine, but motors won't respond until ESP32 is online")
            return False
        
        # Run test in background thread
        threading.Thread(target=_test, daemon=True).start()
    
    def send_motor_command(self, speed):
        """
        Send movement command to ESP32 (NON-BLOCKING)
        speed > 0: Move FORWARD (object is below center)
        speed < 0: Move BACKWARD (object is above center)
        speed = 0: STOP
        """
        def _send_in_background():
            try:
                # Both motors get same speed for linear movement
                params_a = {'motor': 'A', 'speed': speed}
                params_b = {'motor': 'B', 'speed': speed}
                
                # Use very short timeout to fail fast if ESP32 is down
                requests.get(self.esp32_url, params=params_a, timeout=0.1)
                requests.get(self.esp32_url, params=params_b, timeout=0.1)
            except:
                pass  # Silently fail - don't block main thread
        
        # Send command in background thread (non-blocking)
        threading.Thread(target=_send_in_background, daemon=True).start()
        return True
    
    def open_hsv_finder(self):
        """Open HSV Range Finder in a Toplevel window"""
        # Check if window already exists
        if hasattr(self, 'hsv_window') and self.hsv_window and self.hsv_window.winfo_exists():
            self.hsv_window.lift()  # Bring to front if already open
            return
        
        # Create new Toplevel window
        self.hsv_window = Toplevel(self.root)
        self.hsv_window.title("HSV Range Finder")
        self.hsv_window.geometry("1200x600")
        
        # Get IP camera URL from user (with default)
        from tkinter import simpledialog
        camera_url =  "http://10.121.141.31:8080/video"
        
        # Open camera for HSV adjustment
        print(f"🎥 Opening IP camera for HSV adjustment: {camera_url}")
        hsv_cap = cv2.VideoCapture(camera_url)
        
        if not hsv_cap.isOpened():
            print("❌ Error: Could not open IP camera for HSV adjustment")
            from tkinter import messagebox
            messagebox.showerror("Camera Error", "Could not connect to IP camera!")
            self.hsv_window.destroy()
            return
        
        # Optimize for low latency
        hsv_cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        
        # Create slider variables
        l_h = DoubleVar(value=self.lower_hsv[0])
        l_s = DoubleVar(value=self.lower_hsv[1])
        l_v = DoubleVar(value=self.lower_hsv[2])
        u_h = DoubleVar(value=self.upper_hsv[0])
        u_s = DoubleVar(value=self.upper_hsv[1])
        u_v = DoubleVar(value=self.upper_hsv[2])
        
        # Create frames for camera views
        main_frame = LabelFrame(self.hsv_window, text='Main Camera')
        main_frame.place(x=0, y=0)
        vid_label1 = Label(main_frame, width=300, height=300)
        vid_label1.pack()
        
        result_frame = LabelFrame(self.hsv_window, text='Result Camera')
        result_frame.place(x=400, y=0)
        vid_label2 = Label(result_frame, width=300, height=300)
        vid_label2.pack()
        
        mask_frame = LabelFrame(self.hsv_window, text='Binary Mask')
        mask_frame.place(x=800, y=0)
        vid_label3 = Label(mask_frame, width=300, height=300)
        vid_label3.pack()
        
        # Create slider frame
        slider_frame = LabelFrame(self.hsv_window, text='HSV Range Adjustment')
        slider_frame.place(x=50, y=320)
        
        # Lower HSV sliders
        Label(slider_frame, text='Lower H:').grid(row=0, column=0)
        Scale(slider_frame, from_=0, to=179, orient=HORIZONTAL, variable=l_h, length=150).grid(row=0, column=1)
        Label(slider_frame, text='Lower S:').grid(row=1, column=0)
        Scale(slider_frame, from_=0, to=255, orient=HORIZONTAL, variable=l_s, length=150).grid(row=1, column=1)
        Label(slider_frame, text='Lower V:').grid(row=2, column=0)
        Scale(slider_frame, from_=0, to=255, orient=HORIZONTAL, variable=l_v, length=150).grid(row=2, column=1)
        
        # Upper HSV sliders
        Label(slider_frame, text='Upper H:').grid(row=0, column=2, padx=20)
        Scale(slider_frame, from_=0, to=179, orient=HORIZONTAL, variable=u_h, length=150).grid(row=0, column=3)
        Label(slider_frame, text='Upper S:').grid(row=1, column=2)
        Scale(slider_frame, from_=0, to=255, orient=HORIZONTAL, variable=u_s, length=150).grid(row=1, column=3)
        Label(slider_frame, text='Upper V:').grid(row=2, column=2)
        Scale(slider_frame, from_=0, to=255, orient=HORIZONTAL, variable=u_v, length=150).grid(row=2, column=3)
        
        # Apply button
        def apply_hsv():
            self.lower_hsv = np.array([int(l_h.get()), int(l_s.get()), int(l_v.get())])
            self.upper_hsv = np.array([int(u_h.get()), int(u_s.get()), int(u_v.get())])
            print(f"✓ HSV values applied: Lower {self.lower_hsv}, Upper {self.upper_hsv}")
            hsv_cap.release()
            self.hsv_window.destroy()
        
        apply_btn = Button(self.hsv_window, text="Apply & Close", command=apply_hsv, 
                          bg="#000000", fg='white', font=('Arial', 12, 'bold'), 
                          padx=20, pady=10)
        apply_btn.place(x=500, y=500)
        
        # Update function for camera feed with LOW LATENCY
        def update_hsv_frame():
            if not self.hsv_window.winfo_exists():
                hsv_cap.release()
                return
            
            # Use grab() and retrieve() for lower latency
            hsv_cap.grab()
            ret, frame = hsv_cap.retrieve()
            
            if not ret:
                self.hsv_window.after(10, update_hsv_frame)
                return
            
            # Resize for display
            frame = cv2.resize(frame, (300, 300))
            
            # Get current HSV values
            lower = np.array([int(l_h.get()), int(l_s.get()), int(l_v.get())])
            upper = np.array([int(u_h.get()), int(u_s.get()), int(u_v.get())])
            
            # Apply HSV filter
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            mask = cv2.inRange(hsv, lower, upper)
            filtered = cv2.bitwise_and(frame, frame, mask=mask)
            
            # Convert to PhotoImage
            img1 = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img1 = Image.fromarray(img1)
            img1 = ImageTk.PhotoImage(image=img1)
            
            img2 = cv2.cvtColor(filtered, cv2.COLOR_BGR2RGB)
            img2 = Image.fromarray(img2)
            img2 = ImageTk.PhotoImage(image=img2)
            
            img3 = cv2.cvtColor(mask, cv2.COLOR_GRAY2RGB)
            img3 = Image.fromarray(img3)
            img3 = ImageTk.PhotoImage(image=img3)
            
            # Update labels
            vid_label1.config(image=img1)
            vid_label1.image = img1
            vid_label2.config(image=img2)
            vid_label2.image = img2
            vid_label3.config(image=img3)
            vid_label3.image = img3
            
            # Schedule next update
            self.hsv_window.after(10, update_hsv_frame)
        
        # Start updating
        update_hsv_frame()
        
        # Handle window close
        def on_closing():
            hsv_cap.release()
            self.hsv_window.destroy()
        
        self.hsv_window.protocol("WM_DELETE_WINDOW", on_closing)
    
    def detect_blob(self, frame):
        """Detect the colored blob in the frame"""
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, self.lower_hsv, self.upper_hsv)
        
        # Remove noise
        kernel = np.ones((5, 5), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        
        return mask
    
    def get_average_position(self, mask):
        """Calculate average position of all white pixels"""
        y_coords, x_coords = np.where(mask == 255)
        
        if len(x_coords) == 0 or len(y_coords) == 0:
            return None, 0
        
        area = len(x_coords)
        
        if area < self.min_blob_area or area > self.max_blob_area:
            return None, 0
        
        avg_x = int(np.mean(x_coords))
        avg_y = int(np.mean(y_coords))
        
        return (avg_x, avg_y), area
    
    def calculate_motor_speed(self, center, frame_shape):
        """
        Calculate motor speed based on vertical position
        Returns: (speed, command_text)
        
        IMPORTANT: Y-axis movement control
        - Object ABOVE center (low Y value) → Move BACKWARD (negative speed)
        - Object BELOW center (high Y value) → Move FORWARD (positive speed)
        - Object in dead zone → STOP
        """
        height, width = frame_shape[:2]
        frame_center_y = height // 2
        
        if center is None:
            return 0, "STOP - Lost tracking"
        
        cx, cy = center
        
        # Calculate vertical error (positive = object is below center)
        error_y = cy - frame_center_y
        
        # Check if in dead zone
        if abs(error_y) < self.dead_zone:
            return 0, "CENTERED - In dead zone"
        
        # Calculate proportional speed based on error
        # Larger error = faster speed (more aggressive speed curve)
        speed_factor = min(abs(error_y) / (height * 0.4), 1.0)  # Reach max speed at 40% of frame height
        speed = int(self.base_speed + (self.max_speed - self.base_speed) * speed_factor)
        
        # Get minimum speed from trackbar (or default to 180)
        min_speed = getattr(self, 'min_motor_speed', 180)
        speed = max(min_speed, min(speed, self.max_speed))  # Clamp between min and max
        
        if error_y > 0:
            # Object is BELOW center → Move FORWARD
            return speed, f"FORWARD {speed} - Object below (Err: +{error_y}px)"
        else:
            # Object is ABOVE center → Move BACKWARD
            return -speed, f"BACKWARD {speed} - Object above (Err: {error_y}px)"
    
    def draw_overlay(self, frame, center, area, command, motor_speed):
        """Draw tracking information on frame"""
        height, width = frame.shape[:2]
        frame_center_y = height // 2
        
        # Draw horizontal center line
        cv2.line(frame, (0, frame_center_y), (width, frame_center_y), (255, 255, 255), 2)
        
        # Draw dead zone (horizontal band)
        cv2.rectangle(frame, 
                     (0, frame_center_y - self.dead_zone), 
                     (width, frame_center_y + self.dead_zone), 
                     (200, 200, 200), 1)
        
        if center:
            # Draw RED circle at average position
            cv2.circle(frame, center, 10, (0, 0, 255), -1)
            cv2.circle(frame, center, 15, (0, 0, 255), 2)
            
            # Draw line from blob to center line
            cv2.line(frame, center, (center[0], frame_center_y), (0, 255, 255), 2)
            
            # Display info
            cv2.putText(frame, f"Pixels: {area}", (10, 30), 
                       cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            cv2.putText(frame, f"Position: {center}", (10, 60), 
                       cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            cv2.putText(frame, f"Motor Speed: {motor_speed}", (10, 90), 
                       cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
        
        # Display current HSV values (top right corner)
        cv2.putText(frame, f"HSV Lower: [{self.lower_hsv[0]}, {self.lower_hsv[1]}, {self.lower_hsv[2]}]", 
                   (width - 400, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        cv2.putText(frame, f"HSV Upper: [{self.upper_hsv[0]}, {self.upper_hsv[1]}, {self.upper_hsv[2]}]", 
                   (width - 400, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        
        # Display command
        cv2.putText(frame, command, (10, height - 20), 
                   cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        
        # Display help text for HSV adjustment
        cv2.putText(frame, "Press 'a' to adjust HSV", (10, height - 50), 
                   cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 2)
        
        # Display ESP32 connection status
        esp32_status = "ESP32: Connected" if self.esp32_connected else "ESP32: Disconnected"
        status_color = (0, 255, 0) if self.esp32_connected else (0, 0, 255)
        cv2.putText(frame, esp32_status, (width - 250, height - 20),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.6, status_color, 2)
        
        # Draw direction indicator
        if "FORWARD" in command:
            cv2.arrowedLine(frame, (width - 50, height - 50), (width - 50, height - 100), 
                          (0, 255, 0), 3, tipLength=0.3)
        elif "BACKWARD" in command:
            cv2.arrowedLine(frame, (width - 50, height - 100), (width - 50, height - 50), 
                          (0, 0, 255), 3, tipLength=0.3)
        
        return frame
    


def main():
    print("=" * 60)
    print("AUTONOMOUS BLOB TRACKER WITH ESP32 CONTROL")
    print("=" * 60)
    print("\n📋 SETUP INSTRUCTIONS:")
    print("1. Connect all devices to WiFi: 'Subodh's S24'")
    print("2. Start IP Camera Pro app on mobile")
    print("3. Power on your ESP32 (it will auto-connect to the hotspot)")
    print("\n⚡ LATENCY OPTIMIZATION:")
    print("📱 In IP Camera Pro app, set:")
    print("   - Resolution: 640x480 (NOT 1080p!)")
    print("   - FPS: 15-20 (NOT 30!)")
    print("   - Quality: Medium (50-70%)")
    print("\n🎮 CONTROLS:")
    print("  - 'a' - Open HSV adjustment window")
    print("  - 'q' - Quit program")
    print("  - 's' - Display current settings")
    print("  - SPACE - Emergency stop")
    print("\n🤖 TRACKING MODE:")
    print("  - Object ABOVE center → Motors move BACKWARD")
    print("  - Object BELOW center → Motors move FORWARD")
    print("  - Object in dead zone → Motors STOP")
    print("=" * 60)
    
    # Get ESP32 IP address
    esp32_ip = input("\nEnter ESP32 IP address (e.g., 10.121.141.xx): ").strip()
    if not esp32_ip:
        print("❌ Error: ESP32 IP address is required!")
        return
    
    # Get IP Camera URL
    camera_url = input("Enter IP Camera URL (default: http://10.121.141.31:8080/video): ").strip()
    if not camera_url:
        camera_url = "http://10.121.141.31:8080/video"
    
    # Initialize hidden Tkinter root window
    root = Tk()
    root.withdraw()  # Hide the root window
    
    # Initialize tracker with root window
    tracker = AutonomousBlobTracker(esp32_ip, root)
    
    # Open IP camera stream with threaded capture
    print(f"\n🎥 Connecting to IP camera: {camera_url}")
    print("⚡ Using threaded capture for ultra-low latency...")
    cap = ThreadedCamera(camera_url)
    
    # Wait a moment for first frame
    time.sleep(0.5)
    
    if not cap.isOpened():
        print("❌ Error: Could not connect to IP camera")
        print("   Make sure:")
        print("   1. IP Camera Pro app is running on mobile")
        print("   2. Mobile and laptop are on same WiFi network")
        print("   3. Camera URL is correct")
        return
    
    print("\n✓ IP Camera connected successfully")
    print("✓ Threaded low-latency mode enabled")
    print("✓ System ready - Starting autonomous tracking...\n")
    print("💡 Press 'a' to open HSV calibration window")
    
    # Create window
    cv2.namedWindow('Autonomous Blob Tracker')
    
    try:
        while True:
            # Get latest frame from threaded camera
            ret, frame = cap.read()
            
            if not ret or frame is None:
                continue  # Skip this iteration if no frame available
            
            # Detect blob and get mask
            mask = tracker.detect_blob(frame)
            
            # Get average position of all white pixels
            center, area = tracker.get_average_position(mask)
            
            # Calculate motor speed and command
            motor_speed, command = tracker.calculate_motor_speed(center, frame.shape)
            
            # Periodically check ESP32 connection (non-blocking)
            if time.time() - tracker.last_esp32_check >= tracker.esp32_check_interval:
                tracker.last_esp32_check = time.time()
                tracker.test_connection()
            
            # Send command to ESP32 (non-blocking - won't affect video frame rate)
            current_time = time.time()
            if current_time - tracker.last_command_time >= tracker.command_interval:
                tracker.send_motor_command(motor_speed)
                tracker.last_command_time = current_time
            
            # Draw overlay with Adjust button
            frame = tracker.draw_overlay(frame, center, area, command, motor_speed)
            
            # Show frame (only main window, not mask - saves processing)
            cv2.imshow('Autonomous Blob Tracker', frame)
            
            # Minimal wait time for responsiveness
            key = cv2.waitKey(1) & 0xFF
            
            # Update Tkinter only if HSV finder is open (keeps UI responsive)
            if hasattr(tracker, 'hsv_window') and tracker.hsv_window and tracker.hsv_window.winfo_exists():
                try:
                    root.update()
                except:
                    pass
            
            if key == ord('q'):
                print("\nStopping motors and exiting...")
                tracker.send_motor_command(0)
                break
            elif key == ord(' '):  # Emergency stop
                print("\n⚠️ EMERGENCY STOP!")
                tracker.send_motor_command(0)
            elif key == ord('a'):  # Alternative: press 'a' to open adjustment window
                tracker.open_hsv_finder()
            elif key == ord('s'):
                print(f"\n💾 Current Settings:")
                print(f"Lower HSV: {tracker.lower_hsv}")
                print(f"Upper HSV: {tracker.upper_hsv}")
                print(f"Min Area: {tracker.min_blob_area}")
                print(f"Max Area: {tracker.max_blob_area}")
                print(f"Dead Zone: {tracker.dead_zone}")
                print(f"Base Speed: {tracker.base_speed}")
    
    except KeyboardInterrupt:
        print("\n\n⚠️ Keyboard interrupt - Stopping motors...")
        tracker.send_motor_command(0)
    
    finally:
        # Clean shutdown
        tracker.send_motor_command(0)
        cap.release()
        cv2.destroyAllWindows()
        if root:
            try:
                root.destroy()
            except:
                pass
        print("✓ System shutdown complete")

if __name__ == "__main__":
    main()
