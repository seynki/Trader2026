#!/usr/bin/env python3

import requests
import sys
import time
import json
from datetime import datetime

class DerivBotAPITester:
    def __init__(self, base_url="http://localhost:8001"):
        self.base_url = base_url
        self.token = None
        self.tests_run = 0
        self.tests_passed = 0
        self.test_results = []

    def log_result(self, name, success, details=""):
        """Log test result"""
        self.tests_run += 1
        if success:
            self.tests_passed += 1
            print(f"✅ {name}")
        else:
            print(f"❌ {name} - {details}")
        
        self.test_results.append({
            "test": name,
            "success": success,
            "details": details
        })

    def run_test(self, name, method, endpoint, expected_status, data=None, headers=None):
        """Run a single API test"""
        url = f"{self.base_url}/{endpoint}"
        req_headers = {'Content-Type': 'application/json'}
        if self.token:
            req_headers['Authorization'] = f'Bearer {self.token}'
        if headers:
            req_headers.update(headers)

        print(f"\n🔍 Testing {name}...")
        
        try:
            if method == 'GET':
                response = requests.get(url, headers=req_headers, timeout=10)
            elif method == 'POST':
                response = requests.post(url, json=data, headers=req_headers, timeout=10)
            elif method == 'PUT':
                response = requests.put(url, json=data, headers=req_headers, timeout=10)

            success = response.status_code == expected_status
            response_data = {}
            
            try:
                response_data = response.json() if response.text else {}
            except:
                response_data = {"raw_text": response.text}

            if success:
                self.log_result(name, True)
                return True, response_data
            else:
                self.log_result(name, False, f"Expected {expected_status}, got {response.status_code}. Response: {response_data}")
                return False, response_data

        except Exception as e:
            self.log_result(name, False, f"Exception: {str(e)}")
            return False, {}

    def test_health(self):
        """Test health endpoint"""
        success, response = self.run_test(
            "Health Check",
            "GET",
            "api/health",
            200
        )
        return success and response.get('ok') == True

    def test_markets(self):
        """Test markets endpoint"""
        success, response = self.run_test(
            "Markets List",
            "GET", 
            "api/markets",
            200
        )
        if success:
            items = response.get('items', [])
            if len(items) > 0 and any(item.get('symbol') == 'R_75' for item in items):
                self.log_result("Markets - Contains R_75", True)
                return True
            else:
                self.log_result("Markets - Contains R_75", False, "R_75 not found in markets")
                return False
        return False

    def test_auth_register(self, email, password):
        """Test user registration"""
        success, response = self.run_test(
            "User Registration",
            "POST",
            "api/auth/register",
            200,
            data={"email": email, "password": password}
        )
        if success:
            if response.get('email') == email and response.get('id'):
                return True
        return False

    def test_auth_register_duplicate(self, email, password):
        """Test duplicate email registration (should fail)"""
        success, response = self.run_test(
            "Duplicate Email Registration (should fail)",
            "POST", 
            "api/auth/register",
            409,  # Expecting conflict
            data={"email": email, "password": password}
        )
        return success  # Success means we got the expected 409 error

    def test_auth_login(self, email, password):
        """Test user login and get token"""
        success, response = self.run_test(
            "User Login",
            "POST",
            "api/auth/login", 
            200,
            data={"email": email, "password": password}
        )
        if success and 'access_token' in response:
            self.token = response['access_token']
            self.log_result("Login - Token Received", True)
            return True
        else:
            self.log_result("Login - Token Received", False, "No access_token in response")
            return False

    def test_auth_me(self):
        """Test getting current user info"""
        success, response = self.run_test(
            "Get Current User",
            "GET",
            "api/auth/me",
            200
        )
        return success and response.get('email')

    def test_get_settings(self):
        """Test getting settings with new fields"""
        success, response = self.run_test(
            "Get Settings",
            "GET",
            "api/settings",
            200
        )
        if success:
            # Check for new fields
            required_fields = ['stake_mode', 'stake_fixed_amount', 'prob_threshold']
            missing_fields = [field for field in required_fields if field not in response]
            
            if not missing_fields:
                self.log_result("Settings - New Fields Present", True)
                
                # Validate default values
                if response.get('stake_mode') in ['percent_balance', 'fixed']:
                    self.log_result("Settings - Valid stake_mode", True)
                else:
                    self.log_result("Settings - Valid stake_mode", False, f"Invalid stake_mode: {response.get('stake_mode')}")
                
                if isinstance(response.get('prob_threshold'), (int, float)) and 0 <= response.get('prob_threshold') <= 1:
                    self.log_result("Settings - Valid prob_threshold", True)
                else:
                    self.log_result("Settings - Valid prob_threshold", False, f"Invalid prob_threshold: {response.get('prob_threshold')}")
                
                return True
            else:
                self.log_result("Settings - New Fields Present", False, f"Missing fields: {missing_fields}")
                return False
        return False

    def test_put_settings_percent_mode(self):
        """Test updating settings with percent_balance stake mode"""
        settings_data = {
            "symbol": "R_75",
            "stake_mode": "percent_balance",
            "stake_percent": 2.0,
            "stake_fixed_amount": 1.0,
            "duration": 5,
            "duration_unit": "t",
            "prob_threshold": 0.8,
            "wr_period_ticks": 50,
            "oversold_level": -80.0,
            "overbought_level": -20.0,
            "neutral_level": -50.0,
            "trend_window_ticks": 60,
            "min_trades_for_prob": 5,
            "min_dwell_multiplier": 0.8,
            "cooldown_seconds": 60
        }
        
        success, response = self.run_test(
            "Update Settings - Percent Mode",
            "PUT",
            "api/settings",
            200,
            data=settings_data
        )
        
        if success:
            if response.get('stake_mode') == 'percent_balance' and response.get('prob_threshold') == 0.8:
                return True
        return False

    def test_put_settings_fixed_mode(self):
        """Test updating settings with fixed stake mode"""
        settings_data = {
            "symbol": "R_75", 
            "stake_mode": "fixed",
            "stake_percent": 1.0,
            "stake_fixed_amount": 5.0,
            "duration": 10,
            "duration_unit": "s",
            "prob_threshold": 0.75,
            "wr_period_ticks": 50,
            "oversold_level": -80.0,
            "overbought_level": -20.0,
            "neutral_level": -50.0,
            "trend_window_ticks": 60,
            "min_trades_for_prob": 5,
            "min_dwell_multiplier": 0.8,
            "cooldown_seconds": 60
        }
        
        success, response = self.run_test(
            "Update Settings - Fixed Mode",
            "PUT",
            "api/settings",
            200,
            data=settings_data
        )
        
        if success:
            if response.get('stake_mode') == 'fixed' and response.get('stake_fixed_amount') == 5.0:
                return True
        return False

    def test_put_settings_validation(self):
        """Test settings validation"""
        # Test invalid stake_mode
        invalid_settings = {
            "symbol": "R_75",
            "stake_mode": "invalid_mode",
            "stake_percent": 1.0,
            "stake_fixed_amount": 1.0,
            "duration": 5,
            "duration_unit": "t",
            "prob_threshold": 0.75
        }
        
        success, response = self.run_test(
            "Settings Validation - Invalid stake_mode",
            "PUT",
            "api/settings",
            400,  # Expecting validation error
            data=invalid_settings
        )
        
        if not success:
            return False
            
        # Test invalid prob_threshold
        invalid_settings['stake_mode'] = 'percent_balance'
        invalid_settings['prob_threshold'] = 1.5  # > 1
        
        success, response = self.run_test(
            "Settings Validation - Invalid prob_threshold",
            "PUT", 
            "api/settings",
            400,
            data=invalid_settings
        )
        
        return success

    def test_bot_status(self):
        """Test bot status endpoint"""
        success, response = self.run_test(
            "Bot Status",
            "GET",
            "api/bot/status",
            200
        )
        
        if success:
            required_fields = ['running', 'connected', 'symbol']
            missing_fields = [field for field in required_fields if field not in response]
            
            if not missing_fields:
                self.log_result("Bot Status - Required Fields", True)
                return True
            else:
                self.log_result("Bot Status - Required Fields", False, f"Missing: {missing_fields}")
        return False

    def test_bot_state(self):
        """Test bot state endpoint"""
        success, response = self.run_test(
            "Bot State",
            "GET",
            "api/bot/state",
            200
        )
        
        if success:
            if 'should_run' in response:
                self.log_result("Bot State - should_run field", True)
                return True
            else:
                self.log_result("Bot State - should_run field", False, "should_run field missing")
        return False

    def test_bot_start(self):
        """Test bot start endpoint"""
        success, response = self.run_test(
            "Bot Start",
            "POST",
            "api/bot/start",
            200,
            data={"symbol": "R_75"}
        )
        
        if success:
            # Wait a moment for bot to initialize
            time.sleep(2)
            
            # Check if bot status shows running/connected
            status_success, status_response = self.run_test(
                "Bot Status After Start",
                "GET",
                "api/bot/status", 
                200
            )
            
            if status_success:
                if status_response.get('running'):
                    self.log_result("Bot Start - Running Status", True)
                else:
                    self.log_result("Bot Start - Running Status", False, f"Bot not running: {status_response}")
                
                # Check bot state should_run
                state_success, state_response = self.run_test(
                    "Bot State After Start",
                    "GET",
                    "api/bot/state",
                    200
                )
                
                if state_success and state_response.get('should_run'):
                    self.log_result("Bot Start - should_run=true", True)
                    return True
                else:
                    self.log_result("Bot Start - should_run=true", False, f"should_run not true: {state_response}")
            
        return False

    def test_bot_stop(self):
        """Test bot stop endpoint"""
        success, response = self.run_test(
            "Bot Stop",
            "POST",
            "api/bot/stop",
            200,
            data={}
        )
        
        if success:
            # Wait a moment for bot to stop
            time.sleep(2)
            
            # Check if bot status shows stopped
            status_success, status_response = self.run_test(
                "Bot Status After Stop",
                "GET", 
                "api/bot/status",
                200
            )
            
            if status_success:
                if not status_response.get('running'):
                    self.log_result("Bot Stop - Not Running", True)
                    
                    # Check bot state should_run
                    state_success, state_response = self.run_test(
                        "Bot State After Stop",
                        "GET",
                        "api/bot/state",
                        200
                    )
                    
                    if state_success and not state_response.get('should_run'):
                        self.log_result("Bot Stop - should_run=false", True)
                        return True
                    else:
                        self.log_result("Bot Stop - should_run=false", False, f"should_run not false: {state_response}")
                else:
                    self.log_result("Bot Stop - Not Running", False, "Bot still running after stop")
        
        return False

    def test_trades_endpoint(self):
        """Test trades endpoint"""
        success, response = self.run_test(
            "Trades List",
            "GET",
            "api/trades?limit=10",
            200
        )
        
        if success:
            if 'items' in response and isinstance(response['items'], list):
                self.log_result("Trades - Valid Response Format", True)
                return True
            else:
                self.log_result("Trades - Valid Response Format", False, "Missing or invalid items field")
        return False

def main():
    print("🚀 Starting Deriv Bot API Tests")
    print("=" * 50)
    
    tester = DerivBotAPITester("http://localhost:8001")
    
    # Generate unique test user
    timestamp = datetime.now().strftime('%H%M%S')
    test_email = f"test_user_{timestamp}@example.com"
    test_password = "TestPass123!"
    
    print(f"Using test user: {test_email}")
    
    # Run all tests
    all_passed = True
    
    # Basic connectivity
    if not tester.test_health():
        print("❌ Health check failed - stopping tests")
        return 1
        
    if not tester.test_markets():
        print("❌ Markets test failed")
        all_passed = False
    
    # Auth tests
    if not tester.test_auth_register(test_email, test_password):
        print("❌ Registration failed - stopping auth tests")
        all_passed = False
    else:
        # Test duplicate registration
        if not tester.test_auth_register_duplicate(test_email, test_password):
            print("❌ Duplicate registration test failed")
            all_passed = False
            
        if not tester.test_auth_login(test_email, test_password):
            print("❌ Login failed - stopping protected endpoint tests")
            all_passed = False
        else:
            if not tester.test_auth_me():
                print("❌ Get current user failed")
                all_passed = False
            
            # Settings tests (require auth)
            if not tester.test_get_settings():
                print("❌ Get settings failed")
                all_passed = False
                
            if not tester.test_put_settings_percent_mode():
                print("❌ Update settings (percent mode) failed")
                all_passed = False
                
            if not tester.test_put_settings_fixed_mode():
                print("❌ Update settings (fixed mode) failed") 
                all_passed = False
                
            if not tester.test_put_settings_validation():
                print("❌ Settings validation failed")
                all_passed = False
            
            # Bot tests (require auth)
            if not tester.test_bot_status():
                print("❌ Bot status failed")
                all_passed = False
                
            if not tester.test_bot_state():
                print("❌ Bot state failed")
                all_passed = False
                
            if not tester.test_bot_start():
                print("❌ Bot start failed")
                all_passed = False
            else:
                # Only test stop if start succeeded
                if not tester.test_bot_stop():
                    print("❌ Bot stop failed")
                    all_passed = False
            
            if not tester.test_trades_endpoint():
                print("❌ Trades endpoint failed")
                all_passed = False
    
    # Print summary
    print("\n" + "=" * 50)
    print(f"📊 Test Results: {tester.tests_passed}/{tester.tests_run} passed")
    
    if all_passed and tester.tests_passed == tester.tests_run:
        print("🎉 All tests passed!")
        return 0
    else:
        print("💥 Some tests failed!")
        
        # Print failed tests
        failed_tests = [r for r in tester.test_results if not r['success']]
        if failed_tests:
            print("\nFailed tests:")
            for test in failed_tests:
                print(f"  ❌ {test['test']}: {test['details']}")
        
        return 1

if __name__ == "__main__":
    sys.exit(main())